# Cloud Uploader for NVDA - uploads files to litterbox.catbox.moe (no account/API key needed)

import os
import sys
import threading
import time
import ctypes
import http.client
import mimetypes
import re
import select
import socket
import uuid
import urllib.parse
import urllib.request
import webbrowser
import zipfile
import json
import datetime
import wave
import math
import shutil
import subprocess
import tempfile
import array
import base64
import cmath
import hashlib
import logging
import collections

try:
	# Stdlib audioop was removed in Python 3.13 (NVDA 2026.1+). Without it,
	# every mix/resample/gain call below silently drops to the pure-Python
	# per-sample fallback loops, which is what was causing the multi-second
	# freeze after stopping a recording (a few minutes of 48kHz stereo audio
	# is tens of millions of samples processed one at a time in Python).
	# Prefer the real stdlib module when it's still present (NVDA < 2026.1),
	# otherwise fall back to the bundled audioop-lts build, which is the
	# same C implementation and keeps mix/resample at the original speed.
	import audioop
except ImportError:
	try:
		_libDir = os.path.join(os.path.dirname(__file__), "lib64")
		if _libDir not in sys.path:
			sys.path.insert(0, _libDir)
		import audioop
	except ImportError:
		audioop = None

import addonHandler
import api
import config
import core
import globalPluginHandler
import globalVars
import gui
import gui.guiHelper
import gui.settingsDialogs
import ui
import wx
from logHandler import log

# A rolling, in-memory copy of Cloud Uploader's own log lines, viewable and
# copyable from Settings - much faster to hand over for debugging than
# asking someone to dig the right lines out of NVDA's full log file.
_debugLogBuffer = collections.deque(maxlen=300)


class _CloudUploaderLogCapture(logging.Handler):
	def emit(self, record):
		try:
			message = record.getMessage()
		except Exception:
			return
		if "Cloud Uploader" not in message:
			return
		try:
			timestamp = time.strftime("%H:%M:%S", time.localtime(record.created))
			line = "%s [%s] %s" % (timestamp, record.levelname, message)
			if record.exc_info:
				import traceback
				line += "\n" + "".join(traceback.format_exception(*record.exc_info))
			_debugLogBuffer.append(line)
		except Exception:
			pass


if not any(isinstance(h, _CloudUploaderLogCapture) for h in log.handlers):
	_captureHandler = _CloudUploaderLogCapture()
	_captureHandler.setLevel(logging.DEBUG)
	log.addHandler(_captureHandler)

addonHandler.initTranslation()

UPLOAD_HOST = "litterbox.catbox.moe"
UPLOAD_PATH = "/resources/internals/api.php"
HISTORY_MAX_ENTRIES_DEFAULT = 50

# Bump this only when the wording of TERMS_TEXT below meaningfully changes.
# Everyone who already agreed will then see the notice again; a new add-on
# version alone (new features, bug fixes) will NOT re-trigger it.
TERMS_VERSION = "7"

TERMS_TEXT = _(
	"Cloud Uploader sends files to free, independently-operated third-party "
	"hosts (Litterbox, Catbox, Gofile, Filebin, Uguu, Buzzheavier, x0.at, "
	"temp.sh, and tmpfile.link), not a "
	"service run by this add-on. Each host has its own file size limits, "
	"content rules, and retention time, and violating a host's rules can get "
	"your uploads deleted and your IP address blocked from that host.\n\n"
	"Dropbox is different, and completely optional: you do not need a "
	"Dropbox account, and you do not need to link anything, for Cloud "
	"Uploader to work. The hosts above need no account. Only link your "
	"Dropbox if you want to use that feature. A Dropbox upload is not "
	"anonymous: if you pick Dropbox, the file goes to your own Dropbox "
	"account, in the Cloud Uploader app folder, and you get a shareable "
	"link. You authorize this yourself in your browser the first time, "
	"the sign-in token is stored on your computer, and anyone with the "
	"link can download the file until you delete it from your Dropbox. "
	"Files there count against your own Dropbox storage. You can "
	"disconnect Dropbox any time in Settings. Dropbox places may be "
	"limited: not necessarily, but at some point new accounts might not "
	"be able to link until more places are available. The other hosts "
	"are not affected by this.\n\n"
	"Deleting from the server only works for Dropbox: in History, or "
	"right after uploading, you can delete a Dropbox file from your "
	"Dropbox, and its link stops working. The other hosts do not let "
	"Cloud Uploader delete your file, so it stays on their server "
	"until it expires or they remove it. Removing an entry from "
	"History only removes it from your history, not from any server.\n\n"
	"In short: only upload content you have the right to share, that is "
	"legal, and that is reasonably sized. Do not rely on any of these hosts "
	"for anything sensitive, permanent, or high-volume.\n\n"
	"Full details for each host, including exact size limits and banned "
	"content, are in this add-on's help."
)

confspec = {
	"defaultHost": "string(default='ask')",
	"autoCopyOnComplete": "boolean(default=false)",
	"maxHistoryEntries": "integer(default=50, min=1, max=200)",
	"showOnlyWorkingHosts": "boolean(default=false)",
	"ffmpegPath": "string(default='')",
	"micDeviceId": "integer(default=-1)",
	"micPreferMono": "boolean(default=false)",
	"systemDeviceId": "string(default='')",
	"silenceSensitivity": "string(default='medium')",
	"noiseReductionSensitivity": "string(default='medium')",
	"autoStartRecording": "boolean(default=false)",
	"showRecordInMenu": "boolean(default=true)",
	"showBackgroundInMenu": "boolean(default=true)",
	"showHistoryInMenu": "boolean(default=true)",
	"recordingFormat": "string(default='mp3')",
	"audioQuality": "string(default='high')",
	"convertYouTubeToMp3": "boolean(default=true)",
	"keepYouTubeDownload": "boolean(default=true)",
	"recordSourceMode": "string(default='mic')",
	"saveSeparateTracks": "boolean(default=false)",
	"micGainDb": "float(default=0.0, min=-20.0, max=20.0)",
	"systemGainDb": "float(default=0.0, min=-20.0, max=20.0)",
	"excludeNVDAAudio": "boolean(default=false)",
	"termsAcceptedVersion": "string(default='')",
	"dropboxRefreshToken": "string(default='')",
}
config.conf.spec["cloudUploader"] = confspec

# (format key, file extension, spoken label)
RECORDING_FORMATS = [
	("mp3", ".mp3", _("MP3")),
	("wav", ".wav", _("WAV")),
	("flac", ".flac", _("FLAC")),
]

# (source mode key, spoken label)
RECORD_SOURCE_MODES = [
	("mic", _("Microphone only")),
	("computer", _("Computer audio only")),
	("both", _("Microphone and computer audio")),
]

# excludeNVDAAudio uses Windows process-loopback capture (Win10 20348+) so
# system audio is recorded while excluding NVDA's process tree. NVDA keeps
# speaking normally; only the recording omits it. Falls back to normal
# loopback (which includes NVDA) on older Windows or if activation fails.


# (quality key, spoken label, mp3 bitrate, ffmpeg sample rate, flac compression level)
AUDIO_QUALITY_LEVELS = [
	("low", _("Low"), "128k", 44100, "5"),
	("medium", _("Medium"), "192k", 44100, "6"),
	("high", _("High"), "320k", 48000, "8"),
]

# (spoken label, litterbox time code, seconds)
EXPIRY_OPTIONS = [
	(_("1 hour"), "1h", 3600),
	(_("12 hours"), "12h", 12 * 3600),
	(_("1 day"), "24h", 24 * 3600),
	(_("3 days"), "72h", 72 * 3600),
]

# (spoken label, gofile expiry code (unused, kept for interface consistency), seconds)
GOFILE_EXPIRY_OPTIONS = [
	(_("Default retention (about 10 days for anonymous uploads)"), None, 10 * 24 * 3600),
]

# (spoken label, catbox expiry code (unused - catbox.moe permanent uploads don't expire), seconds)
CATBOX_EXPIRY_OPTIONS = [
	(_("Permanent, kept indefinitely"), None, 3650 * 24 * 3600),
]
# (spoken label, filebin expiry code (unused, kept for interface consistency), seconds)
FILEBIN_EXPIRY_OPTIONS = [
	(_("Default retention (about 6 days)"), None, 6 * 24 * 3600),
]

# (spoken label, uguu expiry code (unused, kept for interface consistency), seconds)
UGUU_EXPIRY_OPTIONS = [
	(_("Automatic (temporary storage, about 48 hours)"), None, 48 * 3600),
]

# (spoken label, expiry code (unused, kept for interface consistency), seconds)
BUZZHEAVIER_EXPIRY_OPTIONS = [
	(_("Default retention (starts at 15 days, each download adds 3 days, up to 45 days)"), None, 15 * 24 * 3600),
]

X0AT_EXPIRY_OPTIONS = [
	(_("Depends on file size (3 to 100 days, larger files are kept for less time)"), None, 3 * 24 * 3600),
]

# (spoken label, expiry code (unused, kept for interface consistency), seconds)
TEMPSH_EXPIRY_OPTIONS = [
	(_("Default retention (kept 3 days)"), None, 3 * 24 * 3600),
]

TMPFILELINK_EXPIRY_OPTIONS = [
	(_("Default retention (kept 7 days)"), None, 7 * 24 * 3600),
]

# (spoken label, expiry code (unused - Dropbox files stay until the user deletes them), seconds)
DROPBOX_EXPIRY_OPTIONS = [
	(_("Permanent, kept in your Dropbox until you delete it"), None, 3650 * 24 * 3600),
]


def _getHistoryFilePath():
	folder = os.path.join(globalVars.appArgs.configPath, "cloudUploader")
	try:
		os.makedirs(folder, exist_ok=True)
	except Exception:
		pass
	return os.path.join(folder, "history.json")


def _getMusicCloudUploaderFolder():
	"""User-visible recordings live under Music/CloudUploader so they survive
	addon updates (the old location under NVDA's config path is wiped or
	orphaned when the add-on is replaced)."""
	# FOLDERID_Music = {4BD8D571-6D19-48D3-BE97-422220080E43}
	try:
		class _GUID(ctypes.Structure):
			_fields_ = [
				("Data1", ctypes.c_uint32),
				("Data2", ctypes.c_uint16),
				("Data3", ctypes.c_uint16),
				("Data4", ctypes.c_ubyte * 8),
			]
		# 4BD8D571-6D19-48D3-BE97-422220080E43
		folder_id = _GUID(
			0x4BD8D571, 0x6D19, 0x48D3,
			(ctypes.c_ubyte * 8)(0xBE, 0x97, 0x42, 0x22, 0x20, 0x08, 0x0E, 0x43),
		)
		path_ptr = ctypes.c_wchar_p()
		hr = ctypes.windll.shell32.SHGetKnownFolderPath(
			ctypes.byref(folder_id), 0, None, ctypes.byref(path_ptr)
		)
		if hr == 0 and path_ptr.value:
			base = path_ptr.value
			try:
				ctypes.windll.ole32.CoTaskMemFree(path_ptr)
			except Exception:
				pass
			return os.path.join(base, "CloudUploader")
	except Exception:
		pass
	return os.path.join(os.path.expanduser("~"), "Music", "CloudUploader")


def _getRecordingsFolder():
	folder = os.path.join(_getMusicCloudUploaderFolder(), "recordings")
	try:
		os.makedirs(folder, exist_ok=True)
	except Exception:
		pass
	# One-time migration: move leftover clips from the old config-path folder
	# so updating the add-on does not leave them stranded / deleted.
	try:
		oldFolder = os.path.join(
			globalVars.appArgs.configPath, "cloudUploader", "recordings"
		)
		if os.path.isdir(oldFolder) and os.path.abspath(oldFolder) != os.path.abspath(folder):
			for name in os.listdir(oldFolder):
				src = os.path.join(oldFolder, name)
				dst = os.path.join(folder, name)
				if not os.path.isfile(src):
					continue
				if os.path.exists(dst):
					continue
				try:
					shutil.move(src, dst)
				except Exception:
					try:
						shutil.copy2(src, dst)
						os.remove(src)
					except Exception:
						pass
	except Exception:
		pass
	return folder


def _createZipArchive(sourcePath):
	"""Zips a single file or a whole folder and returns the path of
	the zip, which lives in the system temp folder. A file goes in
	at the top level of the zip (song.mp3 -> song.zip, holding
	song.mp3); a folder keeps its relative paths inside
	(folder/sub/file.txt stays sub/file.txt). The name is made unique
	in the temp folder so an older zip is never overwritten. Raises
	on failure; the caller reports it."""
	sourcePath = os.path.abspath(sourcePath)
	if os.path.isfile(sourcePath):
		base = os.path.splitext(os.path.basename(sourcePath))[0] or "file"
		root = os.path.dirname(sourcePath)
		arcRoot = sourcePath
	elif os.path.isdir(sourcePath):
		base = os.path.basename(os.path.normpath(sourcePath)) or "folder"
		root = sourcePath
		arcRoot = None
	else:
		raise ValueError("not a file or a folder: %s" % sourcePath)
	tempDir = tempfile.gettempdir()
	zipName = base + ".zip"
	zipPath = os.path.join(tempDir, zipName)
	counter = 1
	while os.path.exists(zipPath):
		counter += 1
		zipPath = os.path.join(tempDir, "%s (%d).zip" % (base, counter))
	with zipfile.ZipFile(zipPath, "w", zipfile.ZIP_DEFLATED) as zf:
		if arcRoot is not None:
			zf.write(arcRoot, os.path.basename(arcRoot))
		else:
			for dirpath, dirnames, filenames in os.walk(root):
				dirnames.sort()
				for name in sorted(filenames):
					full = os.path.join(dirpath, name)
					zf.write(full, os.path.relpath(full, root))
	return zipPath


def _getDownloadsFolder():
	"""YouTube downloads live under Music/CloudUploader/downloads, a
	sibling of the recordings folder, so downloaded audio is easy to
	find and is not mixed in with microphone recordings. Only new
	downloads go here; files already in the recordings folder are
	left where they are."""
	folder = os.path.join(_getMusicCloudUploaderFolder(), "downloads")
	try:
		os.makedirs(folder, exist_ok=True)
	except Exception:
		pass
	return folder


def _openRecordingsFolder():
	folder = _getRecordingsFolder()
	os.startfile(folder)


def _pruneOldRecordings(maxAgeSeconds=30 * 24 * 3600):
	"""Deletes leftover *temporary* recorded clips older than maxAgeSeconds.
	Only prunes files whose names look like auto-generated session clips
	(nvdaCloudUploaderRec...), not anything the user renamed or saved
	elsewhere. Music/CloudUploader is the permanent home so addon updates
	no longer wipe recordings."""
	folder = _getRecordingsFolder()
	try:
		now = time.time()
		for name in os.listdir(folder):
			# Only auto-named session files from this add-on
			if not name.startswith("nvdaCloudUploaderRec"):
				continue
			path = os.path.join(folder, name)
			try:
				if now - os.path.getmtime(path) > maxAgeSeconds:
					os.remove(path)
			except Exception:
				pass
	except Exception:
		pass


HIGH_QUALITY_CHANNELS = 2


# --- YouTube downloads (yt-dlp) ---
# yt-dlp is deliberately NOT bundled inside the add-on's own code. It
# lives as a separate yt-dlp.exe in the add-on's data folder, so it can be
# downloaded and replaced while NVDA is running: YouTube changes its site
# often, and a yt-dlp that stops working can usually be fixed just by
# swapping in the newest release, no add-on update or NVDA restart needed.
YTDLP_EXE_NAME = "yt-dlp.exe"
YTDLP_RELEASES_LATEST_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe"
YTDLP_RELEASES_LATEST_PAGE_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest"

# Windows 7 cannot run the newest official yt-dlp.exe anymore: since
# release 2024.10.07 the official binaries need Python 3.9, which does
# not run on Windows 7, so the program fails to start with a LoadLibrary
# error. On Windows 7 the add-on therefore uses the Windows 7 build from
# nicolaasjan's yt-dlp fork (an unofficial build kept current for older
# Windows), which tracks the newest upstream releases. The last official
# release whose exe still runs on Windows 7, 2024.09.27, is kept only as
# a last-resort fallback if the fork cannot be downloaded - and note that
# frozen version is old: YouTube has changed since, so it may fail on
# videos the newest yt-dlp handles. (There is no 2024.10.31 release -
# that date comes from a misremembered report.) The api-ms-win-core-path
# DLL shim was tried for this and does not work, so it is not used.
YTDLP_WIN7_FORK_VERSION = "2026.12.01.151057"
YTDLP_WIN7_FORK_DOWNLOAD_URL = "https://github.com/nicolaasjan/yt-dlp/releases/download/2026.12.01.151057/yt-dlp_win7.exe"
YTDLP_WIN7_FORK_LATEST_PAGE_URL = "https://github.com/nicolaasjan/yt-dlp/releases/latest"
# Last-resort fallback on Windows 7 if the fork cannot be downloaded.
YTDLP_WIN7_VERSION = "2024.09.27"
YTDLP_WIN7_DOWNLOAD_URL = "https://github.com/yt-dlp/yt-dlp/releases/download/2024.09.27/yt-dlp.exe"


def _isWindows7():
	"""True on Windows 7 (NT 6.1). Used to pick the last yt-dlp build
	that still runs there. False on other systems, including non-Windows
	platforms where sys.getwindowsversion does not exist."""
	try:
		version = sys.getwindowsversion()
	except Exception:
		return False
	return version.major == 6 and version.minor == 1


def _getYtDlpDownloadUrl():
	"""The yt-dlp.exe download URL for this machine: the Windows 7 fork
	build on Windows 7, the latest official release everywhere else."""
	if _isWindows7():
		return YTDLP_WIN7_FORK_DOWNLOAD_URL
	return YTDLP_RELEASES_LATEST_URL

# Substrings that show up in yt-dlp's output when YouTube changed something
# and the installed yt-dlp is too old to read the page anymore.
YTDLP_EXTRACTOR_ERROR_PATTERNS = (
	"Unable to extract",
	"ExtractorError",
	"Signature extraction failed",
	"nsig extraction failed",
)

_YTDLP_DOWNLOAD_PROGRESS_RE = re.compile(r"\[download\]\s+(\d+(?:\.\d+)?)%")

# A progress message's trailing percent, e.g. ": 42%" at the end of
# "Downloading audio: 42%".
_PROGRESS_PERCENT_RE = re.compile(r":\s*\d+(?:\.\d+)?\s*%\s*$")


def _progressStatus(message):
	"""Returns the status words of a progress message, with any
	trailing percent stripped, e.g. "Downloading audio: 42%" ->
	"Downloading audio" and "Converting to MP3..." ->
	"Converting to MP3". The add-on speaks the status once when a
	phase starts ("Uploading", "Converting to MP3"), but never any
	number: NVDA announces the gauge's changes natively, so
	speaking the percent would only repeat it."""
	return _PROGRESS_PERCENT_RE.sub("", message).rstrip(".").strip()


def _speakProgressStatusOnce(state, message):
	"""Speaks the status words of a progress message once per distinct
	status (tracked in state["lastSpokenStatus"]), never the percent:
	"Downloading audio: 42%" -> "Downloading audio". Call this at a
	phase transition, before the per-percent flood starts, so the
	status is heard instead of being drowned by the gauge's own
	announcements: the per-percent callback shares the same tracker
	and will not repeat a status spoken here. The YouTube flow has
	its own equivalent, GlobalPlugin._speakYtStatus, which tracks
	the status on the plugin instead of in a dict."""
	status = _progressStatus(message)
	if status and status != state.get("lastSpokenStatus"):
		state["lastSpokenStatus"] = status
		ui.message(status)


# ffmpeg conversion progress (see _convertDownloadedAudioToMp3).
# ffmpeg is run with -progress pipe:2, so it writes machine-readable
# key=value lines to stderr, newline-terminated, about twice a
# second: out_time_us is the encoded position in microseconds (the
# older out_time_ms field holds the same microsecond value despite
# its name), and the input header line gives the total Duration:.
# The plain time= stats lines are a fallback for ffmpeg builds
# whose -progress output is missing.
_FFMPEG_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_FFMPEG_OUT_TIME_US_RE = re.compile(r"^out_time_us=(\d+)$")
_FFMPEG_OUT_TIME_MS_RE = re.compile(r"^out_time_ms=(\d+)$")
_FFMPEG_OUT_TIME_RE = re.compile(r"^out_time=(\d+):(\d+):(\d+(?:\.\d+)?)$")
_FFMPEG_TIME_RE = re.compile(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)")


def _ffmpegTimestampToSeconds(hours, minutes, seconds):
	return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def _parseFfmpegDuration(line):
	"""Returns the total length in seconds from ffmpeg's
	"Duration: HH:MM:SS.xx" header line, or None."""
	match = _FFMPEG_DURATION_RE.search(line)
	if not match:
		return None
	return _ffmpegTimestampToSeconds(*match.groups())


def _parseFfmpegElapsed(line):
	"""Returns how far ffmpeg's conversion has got, in seconds, from
	one stderr line, or None. Prefers the -progress out_time_us
	field; falls back to out_time_ms (same microsecond value), the
	out_time timestamp, and the plain time= stats line."""
	match = _FFMPEG_OUT_TIME_US_RE.search(line)
	if match:
		return int(match.group(1)) / 1000000.0
	match = _FFMPEG_OUT_TIME_MS_RE.search(line)
	if match:
		return int(match.group(1)) / 1000000.0
	match = _FFMPEG_OUT_TIME_RE.search(line)
	if match:
		return _ffmpegTimestampToSeconds(*match.groups())
	match = _FFMPEG_TIME_RE.search(line)
	if match:
		return _ffmpegTimestampToSeconds(*match.groups())
	return None


def _ffmpegConversionPercent(elapsedSeconds, durationSeconds):
	"""Conversion percent (0-100) from elapsed vs total seconds, or
	None when the total length is unknown."""
	if not durationSeconds or durationSeconds <= 0:
		return None
	percent = int(elapsedSeconds / durationSeconds * 100)
	return max(0, min(100, percent))


def _getDataFolder():
	"""The add-on's own data folder (history, yt-dlp.exe) under NVDA's
	config path. It survives add-on updates, unlike the add-on's code
	folder."""
	folder = os.path.join(globalVars.appArgs.configPath, "cloudUploader")
	try:
		os.makedirs(folder, exist_ok=True)
	except Exception:
		pass
	return folder


def _getYtDlpPath():
	return os.path.join(_getDataFolder(), YTDLP_EXE_NAME)


def _isYouTubeUrl(text):
	"""Returns the URL if text is a YouTube video link, else None. Accepts
	youtube.com watch, shorts, live, and embed links, and youtu.be short
	links."""
	if not text:
		return None
	text = text.strip()
	try:
		parsed = urllib.parse.urlparse(text)
	except Exception:
		return None
	if parsed.scheme not in ("http", "https"):
		return None
	host = (parsed.netloc or "").lower()
	if host.startswith("www."):
		host = host[4:]
	if host == "youtu.be":
		return text if parsed.path.strip("/") else None
	if host in ("youtube.com", "m.youtube.com", "music.youtube.com"):
		path = parsed.path
		if path == "/watch" or path.startswith("/watch/") or path.startswith("/shorts/") or path.startswith("/live/") or path.startswith("/embed/"):
			return text
	return None


_YOUTUBE_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def _videoIdFromYouTubeUrl(url):
	"""Extracts the 11-character video ID from a YouTube video URL
	(watch?v=, shorts/, live/, embed/, or youtu.be). Returns None if
	the URL is not a YouTube video link or has no valid ID."""
	if not url:
		return None
	try:
		parsed = urllib.parse.urlparse(url.strip())
	except Exception:
		return None
	host = (parsed.netloc or "").lower()
	if host.startswith("www."):
		host = host[4:]
	query = urllib.parse.parse_qs(parsed.query or "")
	if host == "youtu.be":
		candidate = parsed.path.strip("/")
	elif host in ("youtube.com", "m.youtube.com", "music.youtube.com"):
		candidate = ""
		if parsed.path == "/watch":
			values = query.get("v")
			candidate = values[0] if values else ""
		else:
			for prefix in ("/shorts/", "/live/", "/embed/"):
				if parsed.path.startswith(prefix):
					candidate = parsed.path[len(prefix):].split("/")[0]
					break
	else:
		return None
	candidate = (candidate or "").strip()
	if _YOUTUBE_VIDEO_ID_RE.match(candidate):
		return candidate
	return None


def _videoIdFromYouTubePageText(text):
	"""Looks for a YouTube video ID in downloaded watch-page HTML.
	Checks, in order: the canonical link, the og:url meta tag, then
	"videoId" in the page data. Returns (videoId, strong), where strong
	is True when the ID came from a canonical/og:url link to a YouTube
	video page, and False when it only came from a "videoId" field.
	Returns (None, False) when no ID is found."""
	if not text:
		return None, False
	# Canonical link: <link rel="canonical" href="..."> (either
	# attribute order).
	for match in re.finditer(r"<link\b[^>]*>", text, re.IGNORECASE):
		tag = match.group(0)
		if re.search(r"""rel\s*=\s*["']canonical["']""", tag, re.IGNORECASE):
			href = re.search(r"""href\s*=\s*["']([^"']+)["']""", tag, re.IGNORECASE)
			if href:
				videoId = _videoIdFromYouTubeUrl(href.group(1))
				if videoId:
					return videoId, True
	# og:url meta tag: <meta property="og:url" content="..."> (either
	# attribute order).
	for match in re.finditer(r"<meta\b[^>]*>", text, re.IGNORECASE):
		tag = match.group(0)
		if re.search(r"""property\s*=\s*["']og:url["']""", tag, re.IGNORECASE):
			content = re.search(r"""content\s*=\s*["']([^"']+)["']""", tag, re.IGNORECASE)
			if content:
				videoId = _videoIdFromYouTubeUrl(content.group(1))
				if videoId:
					return videoId, True
	# videoId in the page data (ytInitialPlayerResponse etc.).
	match = re.search(r'"videoId"\s*:\s*"([A-Za-z0-9_-]{11})"', text)
	if match:
		return match.group(1), False
	return None, False


_WATCH_PAGE_NAME_RE = re.compile(r"^watch(\[\d+\])?(\.html?)?$", re.IGNORECASE)
# Browser-cache folders the picker downloads pages into. A bare folder
# just called "temp" or "tmp" anywhere does NOT count: a user may well
# keep their own files in one, and only the picker's cache locations
# (plus the Windows %TEMP% folder, ...\AppData\Local\Temp) are a real
# signal that the file came from the picker rather than the user.
_PICKER_TEMP_PARTS = ("inetcache", "temporary internet files")


def _looksLikePickerDownloadedPage(path):
	"""True when a file looks like a web page the Windows file picker
	downloaded itself: named like the picker's cache copy of a watch
	page (watch, watch[1], watch[2]...), or sitting in a browser-cache
	folder or the Windows temp folder."""
	if not path:
		return False
	if _WATCH_PAGE_NAME_RE.match(os.path.basename(path)):
		return True
	try:
		parts = [part.lower() for part in os.path.normpath(path).split(os.sep)]
	except Exception:
		return False
	if any(part in _PICKER_TEMP_PARTS for part in parts):
		return True
	# The Windows temp folder (%TEMP% = ...\AppData\Local\Temp).
	return "appdata" in parts and "temp" in parts


def _parseYtDlpVersion(versionString):
	"""Parses a yt-dlp version like "2025.12.08" into an (int, int, int)
	tuple for comparison. The Windows 7 fork reports four-part versions
	like "2026.12.01.151057", so 3 or 4 parts are accepted. Returns None
	if it doesn't look like one."""
	if not versionString:
		return None
	try:
		parts = versionString.strip().split(".")
		if len(parts) not in (3, 4):
			return None
		return tuple(int(part) for part in parts)
	except Exception:
		return None


# Last known versions of the helper tools, filled in whenever the add-on
# actually runs one of them (during an upload or a download). The Settings
# panel only reads this cache and never runs the tools itself, so opening
# it is instant even when a tool is slow to start. A key is present only
# after its tool has been checked during this session; the value is the
# version string, or None when the tool was checked and is not installed.
_VERSION_CACHE = {}

# Still-running helper processes: the yt-dlp download and, while a
# downloaded YouTube audio file is being converted to MP3, the ffmpeg
# conversion (see _convertDownloadedAudioToMp3). Version checks use
# subprocess.run, which waits for the child itself, and the other
# ffmpeg encodes also run through subprocess.run (with a timeout, see
# _runFfmpeg). terminate() kills everything still registered, so no
# helper process is left running after the add-on was used.
_RUNNING_PROCESSES = set()
_RUNNING_PROCESSES_LOCK = threading.Lock()


def _registerChildProcess(proc):
	"""Records a long-lived child process so it can be killed on
	cancel, on error, or when NVDA shuts down."""
	try:
		with _RUNNING_PROCESSES_LOCK:
			_RUNNING_PROCESSES.add(proc)
	except Exception:
		pass


def _unregisterChildProcess(proc):
	"""Forgets a child process that has finished."""
	try:
		with _RUNNING_PROCESSES_LOCK:
			_RUNNING_PROCESSES.discard(proc)
	except Exception:
		pass


def _terminateProcessTree(proc):
	"""Terminates a child process and its whole child tree. Plain
	terminate() is not enough: yt-dlp spawns qjs.exe as a child on
	Windows 7, and killing only yt-dlp would leave it running. On
	Windows, taskkill /T kills the tree while the parent is still
	alive; elsewhere terminate() and kill() are the fallback."""
	if proc is None:
		return
	try:
		if proc.poll() is not None:
			return
	except Exception:
		return
	if os.name == "nt":
		try:
			creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
			subprocess.run(
				["taskkill", "/F", "/T", "/PID", str(proc.pid)],
				stdout=subprocess.DEVNULL,
				stderr=subprocess.DEVNULL,
				creationflags=creationflags,
				timeout=10,
			)
		except Exception:
			pass
		try:
			proc.wait(timeout=5)
			return
		except Exception:
			pass
	try:
		proc.terminate()
	except Exception:
		pass
	try:
		proc.wait(timeout=5)
		return
	except Exception:
		pass
	try:
		proc.kill()
	except Exception:
		pass
	try:
		proc.wait(timeout=5)
	except Exception:
		pass


def _terminateAllChildProcesses():
	"""Kills every still-running helper process (used on NVDA
	shutdown)."""
	try:
		with _RUNNING_PROCESSES_LOCK:
			procs = list(_RUNNING_PROCESSES)
	except Exception:
		return
	for proc in procs:
		_terminateProcessTree(proc)
		_unregisterChildProcess(proc)


def _getInstalledYtDlpVersion():
	"""Runs the installed yt-dlp.exe --version. Returns the version string
	(e.g. "2025.12.08") or None if yt-dlp is not installed or won't run.
	Records the result in _VERSION_CACHE."""
	exePath = _getYtDlpPath()
	if not os.path.isfile(exePath):
		_VERSION_CACHE["ytdlp"] = None
		return None
	try:
		creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
		result = subprocess.run(
			[exePath, "--version"],
			stdout=subprocess.PIPE,
			stderr=subprocess.STDOUT,
			creationflags=creationflags,
			timeout=30,
		)
		lines = (result.stdout or b"").decode("utf-8", errors="replace").strip().splitlines()
		if lines:
			version = lines[0].strip()
			if _parseYtDlpVersion(version):
				_VERSION_CACHE["ytdlp"] = version
				return version
	except Exception as e:
		log.warning("Cloud Uploader: could not run yt-dlp --version: %s" % e)
	_VERSION_CACHE["ytdlp"] = None
	return None


def _getLatestYtDlpVersion():
	"""Asks GitHub where /releases/latest redirects to and reads the
	version from the tag in the Location header (e.g.
	.../releases/tag/2025.12.08). Using the redirect avoids the GitHub API
	and its rate limits. Returns the version string or None. On Windows 7
	this checks the Windows 7 fork's releases instead of the official
	ones, so it never offers a version that cannot run there."""
	if _isWindows7():
		pageUrl = YTDLP_WIN7_FORK_LATEST_PAGE_URL
	else:
		pageUrl = YTDLP_RELEASES_LATEST_PAGE_URL
	try:
		parsed = urllib.parse.urlparse(pageUrl)
		conn = http.client.HTTPSConnection(parsed.netloc, timeout=15)
		try:
			conn.request("GET", parsed.path, headers={"User-Agent": "NVDA-CloudUploader"})
			resp = conn.getresponse()
			location = resp.getheader("Location") or ""
			resp.read()
		finally:
			conn.close()
		match = re.search(r"/releases/tag/([0-9]+\.[0-9]+\.[0-9]+(?:\.[0-9]+)?)", location)
		if match:
			return match.group(1)
	except Exception as e:
		log.warning("Cloud Uploader: could not check latest yt-dlp version: %s" % e)
	return None


def _isExtractorError(output):
	"""True if yt-dlp's output looks like the extractor failing - the
	signature that YouTube changed something and this yt-dlp is too old."""
	if not output:
		return False
	return any(pattern in output for pattern in YTDLP_EXTRACTOR_ERROR_PATTERNS)


def _ytDlpErrorSummary(output):
	"""Pulls the one useful line out of yt-dlp's output (its ERROR: line),
	so a failure message shows that instead of pages of progress text."""
	if not output:
		return _("Unknown error")
	errorLines = [line for line in output.splitlines() if line.strip().startswith("ERROR:")]
	if errorLines:
		summary = errorLines[-1].strip()[len("ERROR:"):].strip()
		return summary[:300] if summary else _("Unknown error")
	lines = [line.strip() for line in output.splitlines() if line.strip()]
	return lines[-1][:300] if lines else _("Unknown error")


def _uniquePath(path):
	"""Returns path itself if nothing exists there yet, otherwise the same
	name with " (2)", " (3)", ... appended, so a download never
	overwrites an earlier file with the same name."""
	if not os.path.exists(path):
		return path
	base, ext = os.path.splitext(path)
	n = 2
	while True:
		candidate = "%s (%d)%s" % (base, n, ext)
		if not os.path.exists(candidate):
			return candidate
		n += 1


def _downloadYtDlpExeFromUrl(url, progressCallback, cancelEvent):
	"""Downloads yt-dlp.exe from the given GitHub releases URL into the
	data folder (via a temp file, then moved into place).
	progressCallback gets 0-100; raises UploadCancelledError if
	cancelEvent is set. Returns the path of the installed exe."""
	tmpPath = None
	try:
		request = urllib.request.Request(
			url,
			headers={"User-Agent": "NVDA-CloudUploader"},
		)
		with urllib.request.urlopen(request, timeout=60) as response:
			totalSize = 0
			try:
				totalSize = int(response.headers.get("Content-Length") or 0)
			except Exception:
				pass
			fd, tmpPath = tempfile.mkstemp(prefix="yt-dlp-", suffix=".exe")
			downloaded = 0
			with os.fdopen(fd, "wb") as outFile:
				while True:
					if cancelEvent is not None and cancelEvent.is_set():
						raise UploadCancelledError()
					chunk = response.read(64 * 1024)
					if not chunk:
						break
					outFile.write(chunk)
					downloaded += len(chunk)
					if totalSize and progressCallback is not None:
						progressCallback(min(100, int(downloaded * 100 / totalSize)))
		if progressCallback is not None:
			progressCallback(100)
		exePath = _getYtDlpPath()
		# os.replace is atomic on the same drive and overwrites an existing
		# exe, so an update never leaves a half-written file behind.
		os.replace(tmpPath, exePath)
		tmpPath = None
		return exePath
	finally:
		if tmpPath:
			_removeIfExists(tmpPath)


def _downloadYtDlpExe(progressCallback, cancelEvent):
	"""Downloads yt-dlp.exe into the data folder: the Windows 7 fork
	build on Windows 7, the latest official release elsewhere. Returns
	(path, usedFallback): usedFallback is True on Windows 7 when the fork
	could not be downloaded and the old official 2024.09.27 release was
	installed instead. Raises UploadCancelledError if cancelEvent is set."""
	try:
		return _downloadYtDlpExeFromUrl(_getYtDlpDownloadUrl(), progressCallback, cancelEvent), False
	except UploadCancelledError:
		raise
	except Exception:
		if not _isWindows7():
			raise
		log.warning("Cloud Uploader: could not download the Windows 7 yt-dlp fork, falling back to the old official release")
		return _downloadYtDlpExeFromUrl(YTDLP_WIN7_DOWNLOAD_URL, progressCallback, cancelEvent), True


# --- QuickJS (Windows 7 only) ---
# Since yt-dlp 2025.11.12, YouTube downloads need an external JavaScript
# runtime to solve YouTube's JS challenges, and the built-in interpreter
# is no longer enough. On Windows 10/11 the official yt-dlp usually finds
# a runtime on its own, but on Windows 7 the add-on sets up QuickJS
# itself (a tiny free JavaScript runtime) in the data folder and passes
# it to yt-dlp explicitly with --js-runtimes quickjs:<path>. The official
# Windows QuickJS build needs the Universal CRT, which a stock Windows 7
# does not have, so the add-on downloads a MinGW-built qjs.exe
# (qjs-win7.exe, links only msvcrt.dll and kernel32.dll) from Diana's
# qjs-win7 release on GitHub (see QUICKJS_DOWNLOAD_URL below) and installs
# it in the data folder. The api-ms-win-core-path DLL shim was tried
# for this and does not work, so it is not used.
QUICKJS_EXE_NAME = "qjs.exe"
QUICKJS_VERSION = "0.18.0"
QUICKJS_DOWNLOAD_URL = "https://github.com/Nadayy/qjs-win7/releases/download/v0.18.0-win7/qjs-win7.exe"

_QUICKJS_DOWNLOAD_RUNNING = False


def _getQuickJsPath():
	return os.path.join(_getDataFolder(), QUICKJS_EXE_NAME)


def _getInstalledQuickJsVersion():
	"""Runs qjs.exe --version and returns the version number (e.g.
	"0.18.0") or None if QuickJS is not installed or won't run.
	Records the result in _VERSION_CACHE."""
	exePath = _getQuickJsPath()
	if not os.path.isfile(exePath):
		_VERSION_CACHE["quickjs"] = None
		return None
	try:
		creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
		result = subprocess.run(
			[exePath, "--version"],
			stdout=subprocess.PIPE,
			stderr=subprocess.STDOUT,
			creationflags=creationflags,
			timeout=30,
		)
		output = (result.stdout or b"").decode("utf-8", errors="replace").strip()
		match = re.search(r"(\d+\.\d+\.\d+)", output)
		if match:
			_VERSION_CACHE["quickjs"] = match.group(1)
			return match.group(1)
	except Exception as e:
		log.warning("Cloud Uploader: could not run QuickJS --version: %s" % e)
	_VERSION_CACHE["quickjs"] = None
	return None


def _downloadQuickJsExe(progressCallback, cancelEvent):
	"""Downloads qjs.exe (QuickJS) from GitHub releases into the data
	folder (via a temp file, then moved into place), and verifies it runs.
	progressCallback gets 0-100; raises UploadCancelledError if
	cancelEvent is set. Returns the path of the installed qjs.exe."""
	tmpPath = None
	try:
		request = urllib.request.Request(
			QUICKJS_DOWNLOAD_URL,
			headers={"User-Agent": "NVDA-CloudUploader"},
		)
		with urllib.request.urlopen(request, timeout=60) as response:
			totalSize = 0
			try:
				totalSize = int(response.headers.get("Content-Length") or 0)
			except Exception:
				pass
			fd, tmpPath = tempfile.mkstemp(prefix="quickjs-", suffix=".exe")
			downloaded = 0
			with os.fdopen(fd, "wb") as outFile:
				while True:
					if cancelEvent is not None and cancelEvent.is_set():
						raise UploadCancelledError()
					chunk = response.read(64 * 1024)
					if not chunk:
						break
					outFile.write(chunk)
					downloaded += len(chunk)
					if totalSize and progressCallback is not None:
						progressCallback(min(100, int(downloaded * 100 / totalSize)))
		if progressCallback is not None:
			progressCallback(100)
		exePath = _getQuickJsPath()
		os.replace(tmpPath, exePath)
		tmpPath = None
		# Verify it actually runs before claiming success.
		if _getInstalledQuickJsVersion() is None:
			raise Exception(_("The downloaded QuickJS could not be run."))
		return exePath
	finally:
		if tmpPath:
			_removeIfExists(tmpPath)


def startQuickJsDownload(parent, onSuccess, onFailure):
	"""Installs QuickJS into the add-on's data folder with a progress
	dialog and Cancel, by downloading it from GitHub. Must be called on
	the main thread. onSuccess(path) is called with the installed qjs.exe
	path; onFailure(error) is called with None if the setup was
	cancelled, or the error text if it failed. Both are called on the
	main thread via wx.CallAfter. Returns True if the setup was started,
	False if one is already running (in which case neither callback is
	called)."""
	global _QUICKJS_DOWNLOAD_RUNNING
	if _QUICKJS_DOWNLOAD_RUNNING:
		return False
	_QUICKJS_DOWNLOAD_RUNNING = True
	cancelEvent = _CancelToken()
	state = {"dialog": None, "lastSpokenStatus": None}

	def updateProgress(percent, message):
		# Speak the phase status once when it starts ("Downloading
		# QuickJS"), never the percent: NVDA announces the gauge's
		# changes natively, so speaking the percent would only
		# repeat it. Spoken BEFORE the gauge moves, and also at the
		# transition below, so the status is queued ahead of the
		# gauge's own announcement instead of being drowned by it.
		dlg = state["dialog"]
		if not dlg:
			return
		_speakProgressStatusOnce(state, message)
		try:
			dlg.updateProgress(percent, message)
		except RuntimeError:
			return

	def onProgress(percent):
		message = _("Downloading QuickJS: {percent}%").format(percent=percent)
		wx.CallAfter(updateProgress, percent, message)

	def onCancelRequested():
		cancelEvent.set()

	def closeDialog():
		dlg = state["dialog"]
		state["dialog"] = None
		if dlg is None:
			return
		try:
			dlg.stopTimer()
			dlg.Hide()
		except Exception:
			pass
		gui.mainFrame.postPopup()
		wx.CallAfter(dlg.Destroy)

	def finish(kind, value):
		# Runs on the main thread via wx.CallAfter.
		global _QUICKJS_DOWNLOAD_RUNNING
		_QUICKJS_DOWNLOAD_RUNNING = False
		closeDialog()
		if kind == "done":
			onSuccess(value)
		else:
			onFailure(value if kind == "failed" else None)

	def threadBody():
		try:
			path = _downloadQuickJsExe(onProgress, cancelEvent)
		except UploadCancelledError:
			wx.CallAfter(finish, "cancelled", None)
			return
		except Exception as e:
			log.error("Cloud Uploader: QuickJS setup failed: %s" % e)
			wx.CallAfter(finish, "failed", str(e))
			return
		wx.CallAfter(finish, "done", path)

	gui.mainFrame.prePopup()
	dlg = UploadProgressDialog(parent, _("Downloading QuickJS"), _("Downloading QuickJS..."))
	state["dialog"] = dlg
	dlg.setOnCancel(onCancelRequested)
	dlg.Show()
	dlg.SetFocus()
	# Say the phase out loud now, before the download thread starts:
	# the first per-percent tick can follow milliseconds later, and
	# its gauge announcement can drown a status spoken from inside
	# the flood. The callback shares the tracker, so this is not
	# repeated.
	_speakProgressStatusOnce(state, _("Downloading QuickJS..."))
	thread = threading.Thread(target=threadBody, daemon=True)
	thread.start()
	return True


def _findFfmpeg():
	configuredPath = ""
	try:
		configuredPath = config.conf["cloudUploader"]["ffmpegPath"]
	except Exception:
		pass
	if configuredPath and os.path.isfile(configuredPath):
		return configuredPath
	# A copy downloaded by the add-on itself lives in the data folder.
	downloadedPath = _getFfmpegDownloadPath()
	if os.path.isfile(downloadedPath):
		return downloadedPath
	found = shutil.which("ffmpeg") or shutil.which("ffmpeg.exe")
	if found:
		return found
	# NVDA usually runs as a long-lived background process, so it can miss
	# PATH changes made after it started (e.g. installing ffmpeg via winget
	# or an installer after login). Check common install locations too.
	candidates = []
	programFiles = os.environ.get("ProgramFiles", "")
	programFilesX86 = os.environ.get("ProgramFiles(x86)", "")
	localAppData = os.environ.get("LOCALAPPDATA", "")
	chocolatey = os.environ.get("ChocolateyInstall", r"C:\ProgramData\chocolatey")
	if programFiles:
		candidates.append(os.path.join(programFiles, "ffmpeg", "bin", "ffmpeg.exe"))
	if programFilesX86:
		candidates.append(os.path.join(programFilesX86, "ffmpeg", "bin", "ffmpeg.exe"))
	if localAppData:
		candidates.append(os.path.join(localAppData, "Microsoft", "WinGet", "Links", "ffmpeg.exe"))
		candidates.append(os.path.join(localAppData, "Programs", "ffmpeg", "bin", "ffmpeg.exe"))
		wingetPackages = os.path.join(localAppData, "Microsoft", "WinGet", "Packages")
		if os.path.isdir(wingetPackages):
			try:
				for entry in os.listdir(wingetPackages):
					if "ffmpeg" in entry.lower():
						for root, _dirs, files in os.walk(os.path.join(wingetPackages, entry)):
							if "ffmpeg.exe" in files:
								candidates.append(os.path.join(root, "ffmpeg.exe"))
			except Exception:
				pass
	candidates.append(os.path.join(chocolatey, "bin", "ffmpeg.exe"))
	for path in candidates:
		if path and os.path.isfile(path):
			return path
	return None


# ffmpeg encodes (recording conversion, denoise) normally finish in
# seconds, but a hung ffmpeg would otherwise run forever:
# subprocess.run waits for it with no limit. Ten minutes is far beyond
# any real encode here, and on timeout the child is killed by
# subprocess.run itself.
_FFMPEG_TIMEOUT_SECONDS = 600


def _runFfmpeg(args):
	creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
	try:
		result = subprocess.run(
			args,
			stdin=subprocess.DEVNULL,
			stdout=subprocess.PIPE,
			stderr=subprocess.STDOUT,
			creationflags=creationflags,
			timeout=_FFMPEG_TIMEOUT_SECONDS,
		)
	except subprocess.TimeoutExpired:
		raise Exception(_("ffmpeg did not finish in time and was stopped."))
	return result


# --- ffmpeg downloads ---
# Like yt-dlp, ffmpeg is deliberately NOT bundled inside the add-on's own
# code. When it is missing, the add-on can download it itself: the release
# zip from gyan.dev is fetched into a temp file, only ffmpeg.exe is
# extracted from it into the add-on's data folder, and it is verified to
# run before the download counts as a success. Keeping it in the data
# folder (rather than the add-on's code folder) means it survives add-on
# updates and can be replaced while NVDA is running.
FFMPEG_EXE_NAME = "ffmpeg.exe"
FFMPEG_RELEASE_ZIP_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"

_FFMPEG_DOWNLOAD_RUNNING = False


def _getFfmpegDownloadPath():
	return os.path.join(_getDataFolder(), FFMPEG_EXE_NAME)


def _getInstalledFfmpegVersion():
	"""Runs ffmpeg -version and returns the version number (e.g. "7.1.1")
	or None if ffmpeg is not installed or won't run.
	Records the result in _VERSION_CACHE."""
	ffmpegPath = _findFfmpeg()
	if not ffmpegPath:
		_VERSION_CACHE["ffmpeg"] = None
		return None
	try:
		creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
		result = subprocess.run(
			[ffmpegPath, "-version"],
			stdout=subprocess.PIPE,
			stderr=subprocess.STDOUT,
			creationflags=creationflags,
			timeout=30,
		)
		output = (result.stdout or b"").decode("utf-8", errors="replace")
		match = re.search(r"ffmpeg version (\S+)", output)
		if match:
			# gyan.dev builds report e.g. "9.1-essentials_build-www.gyan.dev"
			version = match.group(1).split("-")[0]
			_VERSION_CACHE["ffmpeg"] = version
			return version
	except Exception as e:
		log.warning("Cloud Uploader: could not run ffmpeg -version: %s" % e)
	_VERSION_CACHE["ffmpeg"] = None
	return None


def _downloadFfmpegZip(progressCallback, cancelEvent):
	"""Downloads the ffmpeg release essentials zip from gyan.dev, extracts
	only ffmpeg.exe into the data folder (via a temp file, then moved into
	place), and verifies it runs. progressCallback gets 0-100 for the
	download; raises UploadCancelledError if cancelEvent is set. Returns
	the path of the installed ffmpeg.exe."""
	tmpZipPath = None
	tmpExePath = None
	try:
		request = urllib.request.Request(
			FFMPEG_RELEASE_ZIP_URL,
			headers={"User-Agent": "NVDA-CloudUploader"},
		)
		with urllib.request.urlopen(request, timeout=120) as response:
			totalSize = 0
			try:
				totalSize = int(response.headers.get("Content-Length") or 0)
			except Exception:
				pass
			fd, tmpZipPath = tempfile.mkstemp(prefix="ffmpeg-", suffix=".zip")
			downloaded = 0
			with os.fdopen(fd, "wb") as outFile:
				while True:
					if cancelEvent is not None and cancelEvent.is_set():
						raise UploadCancelledError()
					chunk = response.read(64 * 1024)
					if not chunk:
						break
					outFile.write(chunk)
					downloaded += len(chunk)
					if totalSize and progressCallback is not None:
						progressCallback(min(100, int(downloaded * 100 / totalSize)))
		if progressCallback is not None:
			progressCallback(100)
		# ffmpeg.exe sits in a nested folder inside the zip (e.g.
		# ffmpeg-9.1-essentials_build/bin/ffmpeg.exe); find it
		# generically instead of assuming a versioned folder name.
		with zipfile.ZipFile(tmpZipPath, "r") as zf:
			member = None
			for name in zf.namelist():
				normalized = name.replace("\\", "/")
				if normalized.endswith("/bin/ffmpeg.exe") or normalized == "bin/ffmpeg.exe":
					member = name
					break
			if member is None:
				raise Exception(_("The ffmpeg download did not contain ffmpeg.exe."))
			fd, tmpExePath = tempfile.mkstemp(prefix="ffmpeg-", suffix=".exe")
			with os.fdopen(fd, "wb") as outFile:
				with zf.open(member, "r") as inFile:
					while True:
						if cancelEvent is not None and cancelEvent.is_set():
							raise UploadCancelledError()
						chunk = inFile.read(64 * 1024)
						if not chunk:
							break
						outFile.write(chunk)
		exePath = _getFfmpegDownloadPath()
		# os.replace is atomic on the same drive and overwrites an existing
		# exe, so an update never leaves a half-written file behind.
		os.replace(tmpExePath, exePath)
		tmpExePath = None
		# Verify it actually runs before claiming success.
		creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
		result = subprocess.run(
			[exePath, "-version"],
			stdout=subprocess.PIPE,
			stderr=subprocess.STDOUT,
			creationflags=creationflags,
			timeout=30,
		)
		if result.returncode != 0:
			raise Exception(_("The downloaded ffmpeg could not be run."))
		return exePath
	finally:
		if tmpZipPath:
			_removeIfExists(tmpZipPath)
		if tmpExePath:
			_removeIfExists(tmpExePath)


def startFfmpegDownload(parent, onSuccess, onFailure):
	"""Downloads ffmpeg into the add-on's data folder with a progress
	dialog and Cancel. Must be called on the main thread. onSuccess(path)
	is called with the installed ffmpeg.exe path; onFailure(error) is
	called with None if the download was cancelled, or the error text if
	it failed. Both are called on the main thread via wx.CallAfter.
	Returns True if the download was started, False if one is already
	running (in which case neither callback is called)."""
	global _FFMPEG_DOWNLOAD_RUNNING
	if _FFMPEG_DOWNLOAD_RUNNING:
		return False
	_FFMPEG_DOWNLOAD_RUNNING = True
	cancelEvent = _CancelToken()
	state = {"dialog": None, "lastSpokenStatus": None}

	def updateProgress(percent, message):
		# Speak the phase status once when it starts ("Downloading
		# ffmpeg"), never the percent: NVDA announces the gauge's
		# changes natively, so speaking the percent would only
		# repeat it. Spoken BEFORE the gauge moves, and also at the
		# transition below, so the status is queued ahead of the
		# gauge's own announcement instead of being drowned by it.
		dlg = state["dialog"]
		if not dlg:
			return
		_speakProgressStatusOnce(state, message)
		try:
			dlg.updateProgress(percent, message)
		except RuntimeError:
			return

	def onProgress(percent):
		wx.CallAfter(
			updateProgress,
			percent,
			_("Downloading ffmpeg: {percent}%").format(percent=percent),
		)

	def onCancelRequested():
		cancelEvent.set()

	def closeDialog():
		dlg = state["dialog"]
		state["dialog"] = None
		if dlg is None:
			return
		try:
			dlg.stopTimer()
			dlg.Hide()
		except Exception:
			pass
		gui.mainFrame.postPopup()
		wx.CallAfter(dlg.Destroy)

	def finish(kind, value):
		# Runs on the main thread via wx.CallAfter.
		global _FFMPEG_DOWNLOAD_RUNNING
		_FFMPEG_DOWNLOAD_RUNNING = False
		closeDialog()
		if kind == "done":
			onSuccess(value)
		else:
			onFailure(value if kind == "failed" else None)

	def threadBody():
		try:
			path = _downloadFfmpegZip(onProgress, cancelEvent)
		except UploadCancelledError:
			wx.CallAfter(finish, "cancelled", None)
			return
		except Exception as e:
			log.error("Cloud Uploader: ffmpeg download failed: %s" % e)
			wx.CallAfter(finish, "failed", str(e))
			return
		wx.CallAfter(finish, "done", path)

	gui.mainFrame.prePopup()
	dlg = UploadProgressDialog(parent, _("Downloading ffmpeg"), _("Downloading ffmpeg..."))
	state["dialog"] = dlg
	dlg.setOnCancel(onCancelRequested)
	dlg.Show()
	dlg.SetFocus()
	# Say the phase out loud now, before the download thread starts:
	# the first per-percent tick can follow milliseconds later, and
	# its gauge announcement can drown a status spoken from inside
	# the flood. The callback shares the tracker, so this is not
	# repeated.
	_speakProgressStatusOnce(state, _("Downloading ffmpeg..."))
	thread = threading.Thread(target=threadBody, daemon=True)
	thread.start()
	return True


def _encodeToMp3(ffmpegPath, wavPath, mp3Path, bitrate, sampleRate):
	"""Encodes wavPath to an MP3 at the given bitrate/sample rate using
	ffmpeg. Raises with ffmpeg's own output on failure."""
	args = [
		ffmpegPath, "-y", "-i", wavPath,
		"-codec:a", "libmp3lame", "-b:a", bitrate,
		"-ar", str(sampleRate), "-ac", str(HIGH_QUALITY_CHANNELS),
		mp3Path,
	]
	result = _runFfmpeg(args)
	if result.returncode != 0 or not os.path.exists(mp3Path):
		raise Exception((result.stdout or b"").decode("utf-8", errors="replace")[-300:])


def _encodeToFlac(ffmpegPath, wavPath, flacPath, compressionLevel, sampleRate):
	"""Encodes wavPath to a lossless FLAC file using ffmpeg."""
	args = [
		ffmpegPath, "-y", "-i", wavPath,
		"-codec:a", "flac", "-compression_level", compressionLevel,
		"-ar", str(sampleRate), "-ac", str(HIGH_QUALITY_CHANNELS),
		flacPath,
	]
	result = _runFfmpeg(args)
	if result.returncode != 0 or not os.path.exists(flacPath):
		raise Exception((result.stdout or b"").decode("utf-8", errors="replace")[-300:])


def _readWavRaw(path):
	with wave.open(path, "rb") as wf:
		channels = wf.getnchannels()
		sampwidth = wf.getsampwidth()
		framerate = wf.getframerate()
		nframes = wf.getnframes()
		data = bytearray(wf.readframes(nframes))
	return data, channels, sampwidth, framerate


def _writeWavRaw(path, data, channels, sampwidth, framerate):
	with wave.open(path, "wb") as wf:
		wf.setnchannels(channels)
		wf.setsampwidth(sampwidth)
		wf.setframerate(framerate)
		wf.writeframes(bytes(data))


def _removeIfExists(path):
	if path and os.path.exists(path):
		try:
			os.remove(path)
		except Exception:
			pass


# Result codes RecordVoiceDialog.ShowModal() can return, in place of the
# old single "use this recording" wx.ID_OK: the dialog now offers three
# distinct post-recording actions instead of just handing back a path.
RESULT_UPLOAD_SAVE = 9001
RESULT_UPLOAD_NO_SAVE = 9002
RESULT_KEEP_NO_UPLOAD = 9003


_winmm = ctypes.windll.winmm

WAVE_FORMAT_PCM = 1
WAVE_MAPPER = 0xFFFFFFFF
CALLBACK_NULL = 0x00000000
WHDR_DONE = 0x00000001
MMSYSERR_NOERROR = 0


class WAVEFORMATEX(ctypes.Structure):
	_fields_ = [
		("wFormatTag", ctypes.c_ushort),
		("nChannels", ctypes.c_ushort),
		("nSamplesPerSec", ctypes.c_uint32),
		("nAvgBytesPerSec", ctypes.c_uint32),
		("nBlockAlign", ctypes.c_ushort),
		("wBitsPerSample", ctypes.c_ushort),
		("cbSize", ctypes.c_ushort),
	]


class WAVEHDR(ctypes.Structure):
	_fields_ = [
		("lpData", ctypes.c_void_p),
		("dwBufferLength", ctypes.c_uint32),
		("dwBytesRecorded", ctypes.c_uint32),
		("dwUser", ctypes.c_void_p),
		("dwFlags", ctypes.c_uint32),
		("dwLoops", ctypes.c_uint32),
		("lpNext", ctypes.c_void_p),
		("reserved", ctypes.c_void_p),
	]


_winmm.waveInOpen.argtypes = [
	ctypes.POINTER(ctypes.c_void_p), ctypes.c_uint32, ctypes.POINTER(WAVEFORMATEX),
	ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
]
_winmm.waveInOpen.restype = ctypes.c_uint32
_winmm.waveInPrepareHeader.argtypes = [ctypes.c_void_p, ctypes.POINTER(WAVEHDR), ctypes.c_uint32]
_winmm.waveInPrepareHeader.restype = ctypes.c_uint32
_winmm.waveInAddBuffer.argtypes = [ctypes.c_void_p, ctypes.POINTER(WAVEHDR), ctypes.c_uint32]
_winmm.waveInAddBuffer.restype = ctypes.c_uint32
_winmm.waveInStart.argtypes = [ctypes.c_void_p]
_winmm.waveInStart.restype = ctypes.c_uint32
_winmm.waveInStop.argtypes = [ctypes.c_void_p]
_winmm.waveInStop.restype = ctypes.c_uint32
_winmm.waveInReset.argtypes = [ctypes.c_void_p]
_winmm.waveInReset.restype = ctypes.c_uint32
_winmm.waveInUnprepareHeader.argtypes = [ctypes.c_void_p, ctypes.POINTER(WAVEHDR), ctypes.c_uint32]
_winmm.waveInUnprepareHeader.restype = ctypes.c_uint32
_winmm.waveInClose.argtypes = [ctypes.c_void_p]
_winmm.waveInClose.restype = ctypes.c_uint32

_winmm.waveOutOpen.argtypes = [
	ctypes.POINTER(ctypes.c_void_p), ctypes.c_uint32, ctypes.POINTER(WAVEFORMATEX),
	ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
]
_winmm.waveOutOpen.restype = ctypes.c_uint32
_winmm.waveOutPrepareHeader.argtypes = [ctypes.c_void_p, ctypes.POINTER(WAVEHDR), ctypes.c_uint32]
_winmm.waveOutPrepareHeader.restype = ctypes.c_uint32
_winmm.waveOutWrite.argtypes = [ctypes.c_void_p, ctypes.POINTER(WAVEHDR), ctypes.c_uint32]
_winmm.waveOutWrite.restype = ctypes.c_uint32
_winmm.waveOutUnprepareHeader.argtypes = [ctypes.c_void_p, ctypes.POINTER(WAVEHDR), ctypes.c_uint32]
_winmm.waveOutUnprepareHeader.restype = ctypes.c_uint32
_winmm.waveOutReset.argtypes = [ctypes.c_void_p]
_winmm.waveOutReset.restype = ctypes.c_uint32
_winmm.waveOutClose.argtypes = [ctypes.c_void_p]
_winmm.waveOutClose.restype = ctypes.c_uint32
_winmm.waveOutPause.argtypes = [ctypes.c_void_p]
_winmm.waveOutPause.restype = ctypes.c_uint32
_winmm.waveOutRestart.argtypes = [ctypes.c_void_p]
_winmm.waveOutRestart.restype = ctypes.c_uint32

MAXPNAMELEN = 32


class WAVEINCAPSW(ctypes.Structure):
	_fields_ = [
		("wMid", ctypes.c_ushort),
		("wPid", ctypes.c_ushort),
		("vDriverVersion", ctypes.c_uint32),
		("szPname", ctypes.c_wchar * MAXPNAMELEN),
		("dwFormats", ctypes.c_uint32),
		("wChannels", ctypes.c_ushort),
		("wReserved1", ctypes.c_ushort),
	]


_winmm.waveInGetNumDevs.restype = ctypes.c_uint32
_winmm.waveInGetDevCapsW.argtypes = [ctypes.c_uint32, ctypes.POINTER(WAVEINCAPSW), ctypes.c_uint32]
_winmm.waveInGetDevCapsW.restype = ctypes.c_uint32


def _listInputDevices():
	"""Returns a list of (deviceId, name) pairs for available recording
	devices, with deviceId -1 standing for 'system default'."""
	devices = [(-1, _("System default"))]
	try:
		count = _winmm.waveInGetNumDevs()
		for i in range(count):
			caps = WAVEINCAPSW()
			result = _winmm.waveInGetDevCapsW(i, ctypes.byref(caps), ctypes.sizeof(caps))
			if result == MMSYSERR_NOERROR:
				name = caps.szPname or (_("Device {index}").format(index=i))
				devices.append((i, name))
	except Exception as e:
		log.error("Cloud Uploader: could not enumerate recording devices: %s" % e)
	return devices


SILENCE_PRESETS = {
	"light": dict(thresholdRatio=0.08, minSilenceMs=900, keepPaddingMs=350),
	"medium": dict(thresholdRatio=0.15, minSilenceMs=600, keepPaddingMs=250),
	"aggressive": dict(thresholdRatio=0.30, minSilenceMs=350, keepPaddingMs=120),
}


class _WaveInRecorder(object):
	"""Records raw PCM straight from the Windows waveIn API instead of going
	through MCI's "set format" command, which many drivers silently ignore.
	Asking waveInOpen directly for 48kHz/16-bit/stereo makes Windows' audio
	engine do the necessary resampling/channel conversion itself, so the
	requested quality is actually enforced rather than just requested.
	Only falls back to a lower format if the device genuinely rejects
	everything better."""

	CANDIDATE_FORMATS_STEREO = [
		(48000, 2, 16),
		(44100, 2, 16),
		(48000, 1, 16),
		(44100, 1, 16),
	]
	CANDIDATE_FORMATS_MONO = [
		(48000, 1, 16),
		(44100, 1, 16),
	]
	BUFFER_SECONDS = 0.5
	NUM_BUFFERS = 6

	def __init__(self, deviceId=-1, preferMono=False):
		self._handle = None
		self._headers = []
		self._buffers = []
		self._chunks = []
		self._deviceId = deviceId if deviceId is not None else -1
		self._candidateFormats = self.CANDIDATE_FORMATS_MONO if preferMono else self.CANDIDATE_FORMATS_STEREO
		self.samplerate = None
		self.channels = None
		self.bitspersample = 16
		self.usedFallbackDevice = False
		self._capturing = False

	def open(self):
		"""Opens the device and queues buffers without starting capture yet.
		Call startCapture() when both recorders are ready so dual-source
		recordings begin as close together as possible."""
		lastError = None
		deviceIdValue = ctypes.c_uint32(WAVE_MAPPER if self._deviceId < 0 else self._deviceId)
		for rate, channels, bits in self._candidateFormats:
			fmt = WAVEFORMATEX()
			fmt.wFormatTag = WAVE_FORMAT_PCM
			fmt.nChannels = channels
			fmt.nSamplesPerSec = rate
			fmt.wBitsPerSample = bits
			fmt.nBlockAlign = channels * (bits // 8)
			fmt.nAvgBytesPerSec = rate * fmt.nBlockAlign
			fmt.cbSize = 0
			handle = ctypes.c_void_p()
			result = _winmm.waveInOpen(
				ctypes.byref(handle), deviceIdValue, ctypes.byref(fmt),
				None, None, CALLBACK_NULL,
			)
			if result == MMSYSERR_NOERROR:
				self._handle = handle
				self.samplerate = rate
				self.channels = channels
				self.bitspersample = bits
				break
			lastError = result
		if self._handle is None and deviceIdValue.value != WAVE_MAPPER:
			deviceIdValue = ctypes.c_uint32(WAVE_MAPPER)
			for rate, channels, bits in self._candidateFormats:
				fmt = WAVEFORMATEX()
				fmt.wFormatTag = WAVE_FORMAT_PCM
				fmt.nChannels = channels
				fmt.nSamplesPerSec = rate
				fmt.wBitsPerSample = bits
				fmt.nBlockAlign = channels * (bits // 8)
				fmt.nAvgBytesPerSec = rate * fmt.nBlockAlign
				fmt.cbSize = 0
				handle = ctypes.c_void_p()
				result = _winmm.waveInOpen(
					ctypes.byref(handle), deviceIdValue, ctypes.byref(fmt),
					None, None, CALLBACK_NULL,
				)
				if result == MMSYSERR_NOERROR:
					self._handle = handle
					self.samplerate = rate
					self.channels = channels
					self.bitspersample = bits
					self.usedFallbackDevice = True
					break
				lastError = result
		if self._handle is None:
			raise Exception(
				_("The recording device did not accept any supported audio format (error {code})").format(
					code=lastError
				)
			)

		blockAlign = self.channels * (self.bitspersample // 8)
		frameCount = int(self.samplerate * self.BUFFER_SECONDS)
		bufferBytes = max(blockAlign, frameCount * blockAlign)
		for _i in range(self.NUM_BUFFERS):
			buf = ctypes.create_string_buffer(bufferBytes)
			header = WAVEHDR()
			header.lpData = ctypes.cast(buf, ctypes.c_void_p)
			header.dwBufferLength = bufferBytes
			header.dwFlags = 0
			result = _winmm.waveInPrepareHeader(self._handle, ctypes.byref(header), ctypes.sizeof(header))
			if result != MMSYSERR_NOERROR:
				raise Exception(_("Could not prepare the recording buffer (error {code})").format(code=result))
			result = _winmm.waveInAddBuffer(self._handle, ctypes.byref(header), ctypes.sizeof(header))
			if result != MMSYSERR_NOERROR:
				raise Exception(_("Could not queue the recording buffer (error {code})").format(code=result))
			self._buffers.append(buf)
			self._headers.append(header)

	def startCapture(self):
		if self._handle is None or self._capturing:
			return
		result = _winmm.waveInStart(self._handle)
		if result != MMSYSERR_NOERROR:
			raise Exception(_("Could not start recording (error {code})").format(code=result))
		self._capturing = True

	def start(self):
		self.open()
		self.startCapture()

	def poll(self):
		"""Collects any buffers the driver has finished filling and requeues
		them. Call this periodically (e.g. from a wx.Timer) while
		recording, or data will be dropped once all buffers fill up."""
		if self._handle is None:
			return
		for header in self._headers:
			if header.dwFlags & WHDR_DONE:
				length = header.dwBytesRecorded
				if length:
					self._chunks.append(ctypes.string_at(header.lpData, length))
				header.dwFlags &= ~WHDR_DONE
				header.dwBytesRecorded = 0
				_winmm.waveInAddBuffer(self._handle, ctypes.byref(header), ctypes.sizeof(header))

	def stop(self):
		if self._handle is None:
			return b""
		_winmm.waveInStop(self._handle)
		self.poll()
		for header in self._headers:
			_winmm.waveInUnprepareHeader(self._handle, ctypes.byref(header), ctypes.sizeof(header))
		_winmm.waveInClose(self._handle)
		self._handle = None
		return b"".join(self._chunks)

	def abort(self):
		if self._handle is None:
			return
		try:
			_winmm.waveInReset(self._handle)
			for header in self._headers:
				_winmm.waveInUnprepareHeader(self._handle, ctypes.byref(header), ctypes.sizeof(header))
			_winmm.waveInClose(self._handle)
		except Exception:
			pass
		self._handle = None


try:
	import comtypes
	from comtypes import GUID, COMMETHOD, HRESULT, POINTER as _P, COMObject
except ImportError:
	comtypes = None


def _asInt(value):
	"""Normalizes a COM out-parameter that comtypes may hand back as a
	plain int or as a ctypes scalar object, depending on version."""
	if hasattr(value, "value"):
		return value.value
	return int(value)


def _asVoidPtr(value):
	"""Normalizes a COM out-parameter pointer that comtypes may hand back
	as a plain int, a ctypes.c_void_p, or a ctypes pointer object - all
	of which ctypes.cast()/string_at() accept, but not interchangeably
	in every comtypes version."""
	if value is None:
		return None
	if isinstance(value, int):
		return value
	if hasattr(value, "value"):
		v = value.value
		return value if v is None else v
	return value


def _isNullPtr(value):
	"""True if a COM out-pointer (interface, void* or plain address)
	normalizes to NULL. Some drivers hand back NULL with a "success"
	HRESULT, and calling through a NULL interface's vtable is a native
	access violation that no try/except can catch - so it must be
	checked before use."""
	if value is None:
		return True
	v = _asVoidPtr(value)
	if v is None:
		return True
	if isinstance(v, int):
		return v == 0
	try:
		return not bool(v)
	except Exception:
		return False


class _LoopbackRecorder(object):
	"""Captures whatever is playing through the system's default output
	device ("computer audio") via WASAPI loopback, separately from
	_WaveInRecorder (mic input only). Always normalized to 16-bit
	stereo so it mixes predictably with a (possibly mono) mic track."""

	OUT_CHANNELS = 2
	OUT_SAMPWIDTH = 2

	CLSID_MMDeviceEnumerator = GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}") if comtypes else None
	IID_IMMDeviceEnumerator = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}") if comtypes else None
	IID_IAudioClient = GUID("{1CB9AD4C-DBFA-4C32-B178-C2F568A703B2}") if comtypes else None
	IID_IAudioCaptureClient = GUID("{C8ADBD64-E71E-48A0-A4DE-185C395CD317}") if comtypes else None
	IID_IAudioRenderClient = GUID("{F294ACFC-3146-4483-A7BF-ADDCA7C260E2}") if comtypes else None
	IID_IMMDeviceCollection = GUID("{0BD7A1BE-7A1A-44DB-8397-CC5392387B5E}") if comtypes else None
	AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000
	AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM = 0x80000000
	AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY = 0x08000000
	AUDCLNT_SHAREMODE_SHARED = 0
	AUDCLNT_BUFFERFLAGS_SILENT = 0x2

	# A second ActivateAudioInterfaceAsync call for the "VAD\Process_Loopback"
	# exclude device, targeting the same PID as an earlier, already-released
	# call in this same NVDA process, has been observed in the field to fail
	# outright with a generic E_UNEXPECTED ("Catastrophic failure") - even
	# with retries and pauses between them. Reusing the one client that did
	# activate successfully (Stop()/Start() it again for each new recording,
	# instead of re-activating from scratch) sidesteps that entirely. Keyed
	# by PID and kept for the lifetime of the NVDA process; {pid: (client,
	# captureClient)}.
	_processLoopbackCache = {}

	def __init__(self, deviceId=None, excludeProcessId=None):
		self._client = None
		self._captureClient = None
		self._device = None
		self._enumerator = None
		self._chunks = []
		self._deviceId = deviceId or None
		# When set, try Windows process-loopback capture that records all
		# system audio *except* this process tree (NVDA). Requires Win10
		# build 20348+. Falls back to normal device loopback on failure.
		self._excludeProcessId = int(excludeProcessId) if excludeProcessId else None
		self.usedProcessLoopback = False
		self._processLoopbackMode = False
		self.usedFallbackDevice = False
		self.samplerate = None
		self.channels = self.OUT_CHANNELS
		self.bitspersample = self.OUT_SAMPWIDTH * 8
		self._srcChannels = None
		self._srcSampwidth = None
		self._srcIsFloat = False

	def _buildInterfaces(self):
		"""Defines the small slice of IMMDeviceEnumerator/IMMDeviceCollection/
		IMMDevice/IAudioClient/IAudioCaptureClient needed here as comtypes
		interfaces. Built lazily (once) so importing this module never
		touches COM unless a recording using computer audio is actually
		attempted."""
		if hasattr(_LoopbackRecorder, "_IMMDeviceEnumerator"):
			return

		class IAudioCaptureClient(comtypes.IUnknown):
			_iid_ = _LoopbackRecorder.IID_IAudioCaptureClient
			_methods_ = [
				COMMETHOD([], HRESULT, "GetBuffer",
					(["out"], _P(_P(ctypes.c_byte)), "ppData"),
					(["out"], _P(ctypes.c_uint32), "pNumFramesToRead"),
					(["out"], _P(ctypes.c_uint32), "pdwFlags"),
					(["out"], _P(ctypes.c_uint64), "pu64DevicePosition"),
					(["out"], _P(ctypes.c_uint64), "pu64QPCPosition"),
				),
				COMMETHOD([], HRESULT, "ReleaseBuffer",
					(["in"], ctypes.c_uint32, "NumFramesRead"),
				),
				COMMETHOD([], HRESULT, "GetNextPacketSize",
					(["out"], _P(ctypes.c_uint32), "pNumFramesInNextPacket"),
				),
			]

		class IAudioClient(comtypes.IUnknown):
			_iid_ = _LoopbackRecorder.IID_IAudioClient
			_methods_ = [
				COMMETHOD([], HRESULT, "Initialize",
					(["in"], ctypes.c_int, "ShareMode"),
					(["in"], ctypes.c_uint32, "StreamFlags"),
					(["in"], ctypes.c_int64, "hnsBufferDuration"),
					(["in"], ctypes.c_int64, "hnsPeriodicity"),
					(["in"], ctypes.c_void_p, "pFormat"),
					(["in"], ctypes.c_void_p, "AudioSessionGuid"),
				),
				COMMETHOD([], HRESULT, "GetBufferSize", (["out"], _P(ctypes.c_uint32), "pNumBufferFrames")),
				COMMETHOD([], HRESULT, "_GetStreamLatency_unused", (["out"], _P(ctypes.c_int64), "p")),
				COMMETHOD([], HRESULT, "GetCurrentPadding", (["out"], _P(ctypes.c_uint32), "p")),
				COMMETHOD([], HRESULT, "_IsFormatSupported_unused",
					(["in"], ctypes.c_int, "ShareMode"),
					(["in"], ctypes.c_void_p, "pFormat"),
					(["out"], _P(ctypes.c_void_p), "ppClosestMatch"),
				),
				COMMETHOD([], HRESULT, "GetMixFormat", (["out"], _P(ctypes.c_void_p), "ppDeviceFormat")),
				COMMETHOD([], HRESULT, "_GetDevicePeriod_unused",
					(["out"], _P(ctypes.c_int64), "a"), (["out"], _P(ctypes.c_int64), "b")),
				COMMETHOD([], HRESULT, "Start"),
				COMMETHOD([], HRESULT, "Stop"),
				COMMETHOD([], HRESULT, "Reset"),
				COMMETHOD([], HRESULT, "_SetEventHandle_unused", (["in"], ctypes.c_void_p, "e")),
				COMMETHOD([], HRESULT, "GetService",
					(["in"], _P(GUID), "riid"),
					(["out"], _P(ctypes.c_void_p), "ppv"),
				),
			]

		class IMMDevice(comtypes.IUnknown):
			_iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
			_methods_ = [
				COMMETHOD([], HRESULT, "Activate",
					(["in"], _P(GUID), "iid"),
					(["in"], ctypes.c_uint32, "dwClsCtx"),
					(["in"], ctypes.c_void_p, "pActivationParams"),
					(["out"], _P(ctypes.c_void_p), "ppInterface"),
				),
				# Vtable slot kept for layout; friendly-name lookup via
				# IPropertyStore was removed (it caused NVDA crashes).
				COMMETHOD([], HRESULT, "_OpenPropertyStore_unused",
					(["in"], ctypes.c_uint32, "stgmAccess"),
					(["out"], _P(ctypes.c_void_p), "ppProperties"),
				),
				COMMETHOD([], HRESULT, "GetId",
					(["out"], _P(ctypes.c_wchar_p), "ppstrId"),
				),
				COMMETHOD([], HRESULT, "_GetState_unused",
					(["out"], _P(ctypes.c_uint32), "pdwState"),
				),
			]

		class IMMDeviceCollection(comtypes.IUnknown):
			_iid_ = _LoopbackRecorder.IID_IMMDeviceCollection
			_methods_ = [
				COMMETHOD([], HRESULT, "GetCount", (["out"], _P(ctypes.c_uint32), "pcDevices")),
				COMMETHOD([], HRESULT, "Item",
					(["in"], ctypes.c_uint32, "nDevice"),
					(["out"], _P(ctypes.POINTER(IMMDevice)), "ppDevice"),
				),
			]

		class IMMDeviceEnumerator(comtypes.IUnknown):
			_iid_ = _LoopbackRecorder.IID_IMMDeviceEnumerator
			_methods_ = [
				COMMETHOD([], HRESULT, "EnumAudioEndpoints",
					(["in"], ctypes.c_int, "dataFlow"),
					(["in"], ctypes.c_uint32, "dwStateMask"),
					(["out"], _P(ctypes.POINTER(IMMDeviceCollection)), "ppDevices"),
				),
				COMMETHOD([], HRESULT, "GetDefaultAudioEndpoint",
					(["in"], ctypes.c_int, "dataFlow"),
					(["in"], ctypes.c_int, "role"),
					(["out"], _P(ctypes.POINTER(IMMDevice)), "ppEndpoint"),
				),
				COMMETHOD([], HRESULT, "GetDevice",
					(["in"], ctypes.c_wchar_p, "pwstrId"),
					(["out"], _P(ctypes.POINTER(IMMDevice)), "ppDevice"),
				),
			]

		class IAudioRenderClient(comtypes.IUnknown):
			_iid_ = _LoopbackRecorder.IID_IAudioRenderClient
			_methods_ = [
				COMMETHOD([], HRESULT, "GetBuffer",
					(["in"], ctypes.c_uint32, "NumFramesRequested"),
					(["out"], _P(_P(ctypes.c_byte)), "ppData"),
				),
				COMMETHOD([], HRESULT, "ReleaseBuffer",
					(["in"], ctypes.c_uint32, "NumFramesWritten"),
					(["in"], ctypes.c_uint32, "dwFlags"),
				),
			]

		_LoopbackRecorder._IMMDevice = IMMDevice
		_LoopbackRecorder._IMMDeviceCollection = IMMDeviceCollection
		_LoopbackRecorder._IMMDeviceEnumerator = IMMDeviceEnumerator
		_LoopbackRecorder._IAudioClient = IAudioClient
		_LoopbackRecorder._IAudioCaptureClient = IAudioCaptureClient
		_LoopbackRecorder._IAudioRenderClient = IAudioRenderClient

	def open(self):
		"""Prepare the loopback client without starting capture yet.

		If excludeProcessId is set, tries Windows process-loopback capture
		(all system audio except that process tree) so NVDA can keep
		speaking while being omitted from the recording. Requires Windows
		10 build 20348+. On failure, falls back to normal device loopback.
		"""
		if comtypes is None:
			raise Exception(_("Computer audio recording is unavailable on this system"))
		self._buildInterfaces()
		try:
			comtypes.CoInitialize()
		except Exception:
			pass
		if self._excludeProcessId:
			# Probe once: if ActivateAudioInterfaceAsync is not exported by
			# mmdevapi (Windows older than the process-loopback API, or a
			# restricted environment), skip retries and go straight to
			# endpoint loopback. Retrying the same AttributeError three
			# times only wastes time and log noise.
			_plApiAvailable = False
			try:
				_mmdev = ctypes.WinDLL("mmdevapi")
				_plApiAvailable = hasattr(_mmdev, "ActivateAudioInterfaceAsync") and (
					getattr(_mmdev, "ActivateAudioInterfaceAsync", None) is not None
				)
			except Exception:
				_plApiAvailable = False
			if not _plApiAvailable:
				log.warning(
					"Cloud Uploader: ActivateAudioInterfaceAsync not available "
					"on this system - process-loopback exclude is unsupported; "
					"using normal loopback (NVDA audio will be included)"
				)
				self._processLoopbackMode = False
				self.usedProcessLoopback = False
				self._openDeviceLoopback()
				return
			# A second ActivateAudioInterfaceAsync call for the same PID,
			# shortly after a previous recording's process-loopback session
			# closed, has been observed to fail outright with a generic
			# "Catastrophic failure" (E_UNEXPECTED) - the Windows audio
			# engine appears to sometimes need a brief moment to finish
			# tearing down the previous excluded-loopback session before it
			# will hand out a new one for the same process. Retry activation
			# a couple of times with a short, increasing pause before
			# falling back, instead of giving up on the very first failure.
			lastError = None
			for attempt, delay in enumerate((0, 0.3, 0.8)):
				if delay:
					time.sleep(delay)
				try:
					self._openProcessLoopbackExclude(self._excludeProcessId)
					self.usedProcessLoopback = True
					log.info(
						"Cloud Uploader: computer audio using process-loopback "
						"exclude PID %s%s" % (
							self._excludeProcessId,
							"" if attempt == 0 else " (attempt %d)" % (attempt + 1),
						)
					)
					return
				except Exception as e:
					lastError = e
					log.warning(
						"Cloud Uploader: process-loopback exclude activation "
						"attempt %d failed: %s" % (attempt + 1, e)
					)
					self._client = None
					self._captureClient = None
					# Critical: _openProcessLoopbackExclude sets _processLoopbackMode
					# True before activation. If activation fails, that flag must be
					# cleared or startCapture()/poll() will treat this as a live
					# process-loopback session and never Start() the device client
					# or drain packets - resulting in a completely silent recording.
					self._processLoopbackMode = False
					self.usedProcessLoopback = False
					self._plThread = None
			log.warning(
				"Cloud Uploader: process-loopback exclude failed after %d "
				"attempts, falling back to normal loopback (NVDA audio "
				"will be included): %s" % (attempt + 1, lastError)
			)
		# Ensure process-loopback mode is fully off before opening device loopback
		self._processLoopbackMode = False
		self.usedProcessLoopback = False
		self._openDeviceLoopback()

	def _openProcessLoopbackExclude(self, processId):
		"""Run process-loopback exclude entirely on a dedicated MTA thread.

		ActivateAudioInterfaceAsync requires MTA. IAudioClient does not
		marshal reliably across apartments (CoMarshal fails with 0x80040155),
		so Start/poll/Stop all stay on that same worker thread. Chunks are
		appended to self._chunks under a lock for the main thread to read.
		"""
		self._plLock = threading.Lock()
		self._plStartEvent = threading.Event()
		self._plStopEvent = threading.Event()
		self._plReadyEvent = threading.Event()
		self._plError = None
		self._plThread = None
		self._client = "process-loopback"  # truthy sentinel so startCapture proceeds
		self._captureClient = "process-loopback"
		self._srcChannels = 2
		self.samplerate = 48000
		self._srcSampwidth = 4
		self._srcIsFloat = True
		self._capturing = False
		self._processLoopbackMode = True

		recorder = self
		pid = int(processId)

		def _worker():
			AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK = 1
			PROCESS_LOOPBACK_MODE_EXCLUDE_TARGET_PROCESS_TREE = 1
			VT_BLOB = 0x41
			VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK = "VAD\\Process_Loopback"
			WAVE_FORMAT_IEEE_FLOAT = 3
			AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM = 0x80000000
			AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY = 0x08000000
			COINIT_MULTITHREADED = 0x0
			RPC_E_CHANGED_MODE = -2147417850

			def _activate():
				"""Runs one full ActivateAudioInterfaceAsync round-trip and returns a
				freshly-initialized (client, captureClient) pair. Raises on failure.
				Callable more than once in the same worker thread - used both for the
				initial activation and, if the stream later turns out to be dead, for
				a full re-activation rather than just a Stop/Start on a possibly-wedged
				session."""

				class AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS(ctypes.Structure):
					_fields_ = [
						("TargetProcessId", ctypes.c_uint32),
						("ProcessLoopbackMode", ctypes.c_int),
					]

				class AUDIOCLIENT_ACTIVATION_PARAMS(ctypes.Structure):
					_fields_ = [
						("ActivationType", ctypes.c_int),
						("ProcessLoopbackParams", AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS),
					]

				class _BLOB(ctypes.Structure):
					_fields_ = [
						("cbSize", ctypes.c_uint32),
						("pBlobData", ctypes.c_void_p),
					]

				class PROPVARIANT(ctypes.Structure):
					_fields_ = [
						("vt", ctypes.c_uint16),
						("wReserved1", ctypes.c_uint16),
						("wReserved2", ctypes.c_uint16),
						("wReserved3", ctypes.c_uint16),
						("blob", _BLOB),
					]

				class IActivateAudioInterfaceAsyncOperation(comtypes.IUnknown):
					_iid_ = GUID("{72A22D78-CDE4-431D-B8CC-843A71199B6D}")
					_methods_ = [
						COMMETHOD([], HRESULT, "GetActivateResult",
							(["out"], _P(HRESULT), "activateResult"),
							(["out"], _P(_P(comtypes.IUnknown)), "activatedInterface"),
						),
					]

				class IAgileObject(comtypes.IUnknown):
					_iid_ = GUID("{94EA2B94-E9CC-49E0-C0FF-EE64CA8F5B90}")
					_methods_ = []

				class IActivateAudioInterfaceCompletionHandler(comtypes.IUnknown):
					_iid_ = GUID("{41D949AB-9862-444A-80F6-C261334DA5EB}")
					_methods_ = [
						COMMETHOD([], HRESULT, "ActivateCompleted",
							(["in"], ctypes.POINTER(IActivateAudioInterfaceAsyncOperation),
							 "activateOperation"),
						),
					]

				class _CompletionHandler(COMObject):
					_com_interfaces_ = [
						IActivateAudioInterfaceCompletionHandler,
						IAgileObject,
					]

					def __init__(self):
						super(_CompletionHandler, self).__init__()
						self.done = threading.Event()
						self.operation = None

					def ActivateCompleted(self, this, activateOperation):
						self.operation = activateOperation
						self.done.set()
						return 0

				params = AUDIOCLIENT_ACTIVATION_PARAMS()
				params.ActivationType = AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK
				params.ProcessLoopbackParams.TargetProcessId = pid
				params.ProcessLoopbackParams.ProcessLoopbackMode = (
					PROCESS_LOOPBACK_MODE_EXCLUDE_TARGET_PROCESS_TREE
				)

				pv = PROPVARIANT()
				pv.vt = VT_BLOB
				pv.blob.cbSize = ctypes.sizeof(params)
				pv.blob.pBlobData = ctypes.cast(ctypes.byref(params), ctypes.c_void_p)

				handler = _CompletionHandler()
				op = ctypes.POINTER(IActivateAudioInterfaceAsyncOperation)()

				_mmdevapi = ctypes.WinDLL("mmdevapi")
				Activate = _mmdevapi.ActivateAudioInterfaceAsync
				Activate.restype = ctypes.c_long
				handler_ptr = handler.QueryInterface(IActivateAudioInterfaceCompletionHandler)
				hr = Activate(
					VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK,
					ctypes.byref(recorder.IID_IAudioClient),
					ctypes.byref(pv),
					handler_ptr,
					ctypes.byref(op),
				)
				if hr != 0:
					raise Exception(
						"ActivateAudioInterfaceAsync HRESULT 0x%08X" % (hr & 0xFFFFFFFF)
					)
				if not handler.done.wait(timeout=8.0):
					raise Exception("process-loopback activation timed out")

				async_op = handler.operation if handler.operation is not None else op
				try:
					activateHr, unknown = async_op.GetActivateResult()
				except Exception:
					activateHr, unknown = async_op.contents.GetActivateResult()
				activateHr = _asInt(activateHr)
				if activateHr != 0:
					raise Exception(
						"GetActivateResult HRESULT 0x%08X" % (activateHr & 0xFFFFFFFF)
					)
				if unknown is None or _isNullPtr(unknown):
					raise Exception("process-loopback returned no interface")

				newClient = unknown.QueryInterface(recorder._IAudioClient)

				class _Wfx(ctypes.Structure):
					_pack_ = 1
					_fields_ = [
						("wFormatTag", ctypes.c_uint16),
						("nChannels", ctypes.c_uint16),
						("nSamplesPerSec", ctypes.c_uint32),
						("nAvgBytesPerSec", ctypes.c_uint32),
						("nBlockAlign", ctypes.c_uint16),
						("wBitsPerSample", ctypes.c_uint16),
						("cbSize", ctypes.c_uint16),
					]

				wfx = _Wfx()
				wfx.wFormatTag = WAVE_FORMAT_IEEE_FLOAT
				wfx.nChannels = 2
				wfx.nSamplesPerSec = 48000
				wfx.wBitsPerSample = 32
				wfx.nBlockAlign = 8
				wfx.nAvgBytesPerSec = 48000 * 8
				wfx.cbSize = 0

				flags = (
					recorder.AUDCLNT_STREAMFLAGS_LOOPBACK
					| AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM
					| AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY
				)
				newClient.Initialize(
					recorder.AUDCLNT_SHAREMODE_SHARED,
					flags,
					3 * 1000 * 1000, 0,
					ctypes.byref(wfx),
					None,
				)
				capturePtr = newClient.GetService(ctypes.byref(recorder.IID_IAudioCaptureClient))
				if _isNullPtr(capturePtr):
					raise Exception("process-loopback client did not return a capture client")
				newCaptureClient = ctypes.cast(
					_asVoidPtr(capturePtr), ctypes.POINTER(recorder._IAudioCaptureClient)
				)
				return newClient, newCaptureClient

			client = None
			captureClient = None
			usedCachedClient = False
			try:
				ctypes.windll.ole32.CoInitializeEx(None, COINIT_MULTITHREADED)

				cached = _LoopbackRecorder._processLoopbackCache.get(pid)
				if cached is not None:
					client, captureClient = cached
					usedCachedClient = True
					log.info(
						"Cloud Uploader: reusing the process-loopback client "
						"activated earlier this NVDA session instead of "
						"re-activating (re-activation is unreliable for a "
						"second call with the same excluded PID)"
					)
				else:
					client, captureClient = _activate()
					_LoopbackRecorder._processLoopbackCache[pid] = (client, captureClient)

				# Ready for startCapture
				recorder._plReadyEvent.set()

				# Wait until main thread calls startCapture()
				while not recorder._plStopEvent.is_set():
					if recorder._plStartEvent.wait(timeout=0.05):
						break
				if recorder._plStopEvent.is_set():
					return

				try:
					client.Start()
				except Exception as e:
					if not usedCachedClient:
						raise
					# The cached client from an earlier recording is no longer
					# usable (device changed, session torn down, etc.) - drop
					# it and activate fresh rather than failing the recording.
					log.warning(
						"Cloud Uploader: cached process-loopback client could "
						"not Start(), activating fresh instead: %s" % e
					)
					_LoopbackRecorder._processLoopbackCache.pop(pid, None)
					client, captureClient = _activate()
					_LoopbackRecorder._processLoopbackCache[pid] = (client, captureClient)
					usedCachedClient = False
					client.Start()

				# Diagnostic counters only - not used for behavior, just so a
				# failed/silent recording leaves something in the debug log
				# instead of nothing, which is otherwise indistinguishable
				# from "worked fine, nothing else was making sound".
				audioFrameCount = 0
				silentFrameCount = 0
				packetCount = 0
				captureStartClock = time.perf_counter()
				totalCaptureStartClock = captureStartClock
				restartedDeadStream = False
				reactivatedDeadStream = False
				fellBackToDevice = False

				# Capture loop: drain packets until stop
				while not recorder._plStopEvent.is_set():
					# Watchdog: a process-loopback stream has been observed to report
					# a successful Start() and then simply never deliver a single
					# packet - no error, just silence forever. Two escalating
					# recovery attempts, each tried once per recording so a
					# recording that's genuinely just quiet isn't endlessly restarted:
					#  1. Stop/Start the existing stream (cheap, handles a stream
					#     that just needs a kick).
					#  2. If that didn't get packets flowing either, do a full
					#     re-activation - a fresh ActivateAudioInterfaceAsync call,
					#     not just Stop/Start on what may be a wedged session. This
					#     is the stronger fix for the "works the first time, not the
					#     second" pattern, where leftover state from a previous
					#     recording's session seems to be the more likely culprit.
					if (
						not restartedDeadStream
						and packetCount == 0
						and (time.perf_counter() - captureStartClock) > 1.5
					):
						restartedDeadStream = True
						log.warning(
							"Cloud Uploader: process-loopback stream delivered no "
							"packets in 1.5s, restarting the stream once"
						)
						try:
							client.Stop()
							client.Start()
							captureStartClock = time.perf_counter()
						except Exception as e:
							log.error("Cloud Uploader: could not restart the dead process-loopback stream: %s" % e)
					elif (
						restartedDeadStream
						and not reactivatedDeadStream
						and packetCount == 0
						and (time.perf_counter() - captureStartClock) > 1.5
					):
						reactivatedDeadStream = True
						log.warning(
							"Cloud Uploader: restarting the stream didn't help either, "
							"trying a full re-activation"
						)
						try:
							try:
								client.Stop()
							except Exception:
								pass
							newClient, newCaptureClient = _activate()
							client, captureClient = newClient, newCaptureClient
							_LoopbackRecorder._processLoopbackCache[pid] = (client, captureClient)
							client.Start()
							captureStartClock = time.perf_counter()
							log.info("Cloud Uploader: process-loopback re-activation succeeded")
						except Exception as e:
							log.error("Cloud Uploader: process-loopback re-activation failed, giving up on recovery: %s" % e)
					elif (
						reactivatedDeadStream
						and not fellBackToDevice
						and packetCount == 0
						and (time.perf_counter() - captureStartClock) > 1.5
					):
						# Process-loopback activated cleanly but never delivered
						# packets even after Stop/Start and full re-activation.
						# Fall back to ordinary endpoint loopback so the recording
						# still captures system audio (including NVDA) instead of
						# finishing as silence. Keep using this same worker thread
						# so chunks continue to land in the same buffer.
						fellBackToDevice = True
						log.warning(
							"Cloud Uploader: process-loopback still delivered no packets "
							"after recovery - falling back to normal endpoint loopback "
							"(NVDA audio will be included) so recording can continue"
						)
						try:
							try:
								client.Stop()
							except Exception:
								pass
							# Drop the broken PL client from the session cache so a
							# future recording gets a fresh activation attempt.
							_LoopbackRecorder._processLoopbackCache.pop(pid, None)
							client = None
							captureClient = None

							enumerator = comtypes.CoCreateInstance(
								recorder.CLSID_MMDeviceEnumerator,
								interface=recorder._IMMDeviceEnumerator,
								clsctx=comtypes.CLSCTX_ALL,
							)
							if _isNullPtr(enumerator):
								raise Exception("Could not create the audio device enumerator for fallback")
							eRender, eConsole = 0, 0
							device = None
							if recorder._deviceId:
								try:
									device = enumerator.GetDevice(recorder._deviceId)
									if _isNullPtr(device):
										device = None
								except Exception as e:
									log.error(
										"Cloud Uploader: chosen playback device unavailable "
										"during process-loopback fallback: %s" % e
									)
							if device is None:
								device = enumerator.GetDefaultAudioEndpoint(eRender, eConsole)
								recorder.usedFallbackDevice = bool(recorder._deviceId)
							if _isNullPtr(device):
								raise Exception("No playback device is available for computer audio fallback")
							clientPtr = device.Activate(
								ctypes.byref(recorder.IID_IAudioClient),
								comtypes.CLSCTX_ALL,
								None,
							)
							if _isNullPtr(clientPtr):
								raise Exception("The playback device did not return an audio client for fallback")
							client = ctypes.cast(
								_asVoidPtr(clientPtr), ctypes.POINTER(recorder._IAudioClient)
							)
							fmtPtr = client.GetMixFormat()
							if _isNullPtr(fmtPtr):
								raise Exception("The playback device did not return a mix format for fallback")
							fmt = ctypes.cast(
								_asVoidPtr(fmtPtr), ctypes.POINTER(_WAVEFORMATEX_FULL)
							).contents
							recorder._srcChannels = fmt.nChannels
							recorder.samplerate = fmt.nSamplesPerSec
							recorder._srcSampwidth = fmt.wBitsPerSample // 8
							if fmt.wFormatTag == 3:
								recorder._srcIsFloat = True
							elif fmt.wFormatTag == 0xFFFE:
								ext = ctypes.cast(
									_asVoidPtr(fmtPtr),
									ctypes.POINTER(_WAVEFORMATEXTENSIBLE_FULL),
								).contents
								recorder._srcIsFloat = ext.subFormatTag == 3
							else:
								recorder._srcIsFloat = False
							hnsBuffer = 3 * 1000 * 1000  # ~300ms
							try:
								client.Initialize(
									recorder.AUDCLNT_SHAREMODE_SHARED,
									recorder.AUDCLNT_STREAMFLAGS_LOOPBACK,
									hnsBuffer, 0, fmtPtr, None,
								)
							finally:
								try:
									ctypes.windll.ole32.CoTaskMemFree(_asVoidPtr(fmtPtr))
								except Exception:
									pass
							capturePtr = client.GetService(
								ctypes.byref(recorder.IID_IAudioCaptureClient)
							)
							if _isNullPtr(capturePtr):
								raise Exception("Fallback audio client did not return a capture client")
							captureClient = ctypes.cast(
								_asVoidPtr(capturePtr),
								ctypes.POINTER(recorder._IAudioCaptureClient),
							)
							client.Start()
							# Mark that exclusion is no longer in effect so callers
							# do not treat a successful capture as an excluded one,
							# and so the "empty process-loopback" warning is not shown.
							recorder.usedProcessLoopback = False
							recorder._fellBackFromProcessLoopback = True
							captureStartClock = time.perf_counter()
							log.info(
								"Cloud Uploader: endpoint-loopback fallback active "
								"(NVDA audio will be included)"
							)
						except Exception as e:
							log.error(
								"Cloud Uploader: could not fall back to endpoint loopback "
								"after dead process-loopback: %s" % e
							)
							# Leave client/captureClient as None; the drain loop will
							# just sleep until stop. Recording will end empty.
							client = None
							captureClient = None
					try:
						if captureClient is None:
							time.sleep(0.05)
							continue
						drained = False
						while True:
							packetFrames = _asInt(captureClient.GetNextPacketSize())
							if packetFrames == 0:
								break
							drained = True
							packetCount += 1
							dataPtr, numFrames, flags, devPos, qpcPos = captureClient.GetBuffer()
							numFrames = _asInt(numFrames)
							flagsVal = _asInt(flags)
							frameBytes = recorder._srcChannels * recorder._srcSampwidth
							byteLen = numFrames * frameBytes
							if numFrames and not (flagsVal & recorder.AUDCLNT_BUFFERFLAGS_SILENT) and not _isNullPtr(dataPtr):
								raw = ctypes.string_at(_asVoidPtr(dataPtr), byteLen)
								converted = recorder._convertChunk(raw)
								with recorder._plLock:
									recorder._chunks.append(converted)
								audioFrameCount += numFrames
							elif numFrames:
								outFrameBytes = recorder.OUT_CHANNELS * recorder.OUT_SAMPWIDTH
								with recorder._plLock:
									recorder._chunks.append(b"\x00" * (numFrames * outFrameBytes))
								silentFrameCount += numFrames
							captureClient.ReleaseBuffer(numFrames)
						if not drained:
							time.sleep(0.01)
					except Exception as e:
						log.error("Cloud Uploader: process-loopback capture glitch: %s" % e)
						time.sleep(0.05)

				captureDuration = time.perf_counter() - totalCaptureStartClock
				log.info(
					"Cloud Uploader: process-loopback capture ended after %.1fs - "
					"%d packets, %d frames with real audio, %d frames flagged "
					"silent by Windows, stream restart used: %s, re-activation used: %s, "
					"endpoint fallback used: %s"
					% (
						captureDuration, packetCount, audioFrameCount, silentFrameCount,
						restartedDeadStream, reactivatedDeadStream, fellBackToDevice,
					)
				)
				if packetCount == 0 and not fellBackToDevice:
					log.warning(
						"Cloud Uploader: process-loopback capture never received a single "
						"packet from Windows even after recovery attempts - the virtual "
						"capture device did not deliver audio for this recording"
					)

				try:
					client.Stop()
				except Exception:
					pass
				# Final drain
				try:
					while True:
						packetFrames = _asInt(captureClient.GetNextPacketSize())
						if packetFrames == 0:
							break
						dataPtr, numFrames, flags, devPos, qpcPos = captureClient.GetBuffer()
						numFrames = _asInt(numFrames)
						flagsVal = _asInt(flags)
						frameBytes = recorder._srcChannels * recorder._srcSampwidth
						byteLen = numFrames * frameBytes
						if numFrames and not (flagsVal & recorder.AUDCLNT_BUFFERFLAGS_SILENT) and not _isNullPtr(dataPtr):
							raw = ctypes.string_at(_asVoidPtr(dataPtr), byteLen)
							converted = recorder._convertChunk(raw)
							with recorder._plLock:
								recorder._chunks.append(converted)
						elif numFrames:
							outFrameBytes = recorder.OUT_CHANNELS * recorder.OUT_SAMPWIDTH
							with recorder._plLock:
								recorder._chunks.append(b"\x00" * (numFrames * outFrameBytes))
						captureClient.ReleaseBuffer(numFrames)
				except Exception:
					pass
			except Exception as e:
				recorder._plError = e
				recorder._plReadyEvent.set()
			finally:
				client = None
				captureClient = None


		self._plThread = threading.Thread(
			target=_worker, name="CloudUploaderProcessLoopback", daemon=True
		)
		self._plThread.start()
		if not self._plReadyEvent.wait(timeout=12.0):
			self._plStopEvent.set()
			raise Exception("process-loopback activation timed out")
		if self._plError is not None:
			self._plStopEvent.set()
			raise self._plError

	def _openDeviceLoopback(self):
		"""Original endpoint loopback (captures everything including NVDA)."""
		enumerator = comtypes.CoCreateInstance(
			self.CLSID_MMDeviceEnumerator, interface=self._IMMDeviceEnumerator,
			clsctx=comtypes.CLSCTX_ALL,
		)
		if _isNullPtr(enumerator):
			raise Exception("Could not create the audio device enumerator")
		eRender, eConsole = 0, 0
		device = None
		if self._deviceId:
			try:
				device = enumerator.GetDevice(self._deviceId)
				if _isNullPtr(device):
					device = None
			except Exception as e:
				log.error("Cloud Uploader: chosen playback device unavailable, falling back to default: %s" % e)
		if device is None:
			device = enumerator.GetDefaultAudioEndpoint(eRender, eConsole)
			self.usedFallbackDevice = bool(self._deviceId)
		if _isNullPtr(device):
			raise Exception("No playback device is available for computer audio recording")
		CLSCTX_ALL = comtypes.CLSCTX_ALL
		clientPtr = device.Activate(ctypes.byref(self.IID_IAudioClient), CLSCTX_ALL, None)
		if _isNullPtr(clientPtr):
			raise Exception("The playback device did not return an audio client")
		client = ctypes.cast(_asVoidPtr(clientPtr), ctypes.POINTER(self._IAudioClient))

		fmtPtr = client.GetMixFormat()
		if _isNullPtr(fmtPtr):
			raise Exception("The playback device did not return a mix format")
		fmt = ctypes.cast(_asVoidPtr(fmtPtr), ctypes.POINTER(_WAVEFORMATEX_FULL)).contents
		self._srcChannels = fmt.nChannels
		self.samplerate = fmt.nSamplesPerSec
		self._srcSampwidth = fmt.wBitsPerSample // 8
		if fmt.wFormatTag == 3:
			self._srcIsFloat = True
		elif fmt.wFormatTag == 0xFFFE:
			ext = ctypes.cast(_asVoidPtr(fmtPtr), ctypes.POINTER(_WAVEFORMATEXTENSIBLE_FULL)).contents
			self._srcIsFloat = ext.subFormatTag == 3
		else:
			self._srcIsFloat = False

		hnsBuffer = 3 * 1000 * 1000  # ~300ms
		try:
			client.Initialize(
				self.AUDCLNT_SHAREMODE_SHARED,
				self.AUDCLNT_STREAMFLAGS_LOOPBACK,
				hnsBuffer, 0, fmtPtr, None,
			)
		finally:
			try:
				ctypes.windll.ole32.CoTaskMemFree(_asVoidPtr(fmtPtr))
			except Exception:
				pass
		capturePtr = client.GetService(ctypes.byref(self.IID_IAudioCaptureClient))
		if _isNullPtr(capturePtr):
			raise Exception("The audio client did not return a capture client")
		captureClient = ctypes.cast(_asVoidPtr(capturePtr), ctypes.POINTER(self._IAudioCaptureClient))
		self._device = device
		self._enumerator = enumerator
		self._client = client
		self._captureClient = captureClient
		self._capturing = False

	def startCapture(self):
		if self._client is None or getattr(self, "_capturing", False):
			return
		if getattr(self, "_processLoopbackMode", False):
			self._plStartEvent.set()
			self._capturing = True
			return
		self._client.Start()
		self._capturing = True

	def start(self):
		self.open()
		self.startCapture()

	def poll(self):
		if getattr(self, "_processLoopbackMode", False):
			return  # worker thread drains packets continuously
		if self._captureClient is None:
			return
		while True:
			try:
				packetFrames = _asInt(self._captureClient.GetNextPacketSize())
				if packetFrames == 0:
					return
				dataPtr, numFrames, flags, devPos, qpcPos = self._captureClient.GetBuffer()
				numFrames = _asInt(numFrames)
				flags = _asInt(flags)
				frameBytes = self._srcChannels * self._srcSampwidth
				byteLen = numFrames * frameBytes
				if numFrames and not (flags & self.AUDCLNT_BUFFERFLAGS_SILENT) and not _isNullPtr(dataPtr):
					raw = ctypes.string_at(_asVoidPtr(dataPtr), byteLen)
					self._chunks.append(self._convertChunk(raw))
				elif numFrames:
					# Silent packet: emit actual silence of the right (converted) length.
					outFrameBytes = self.OUT_CHANNELS * self.OUT_SAMPWIDTH
					self._chunks.append(b"\x00" * (numFrames * outFrameBytes))
				self._captureClient.ReleaseBuffer(numFrames)
			except Exception as e:
				# A single glitched packet shouldn't take down the whole
				# recording - log it and just stop draining for this tick;
				# the next poll (or the final one in stop()) picks back up.
				log.error("Cloud Uploader: computer audio capture glitch: %s" % e)
				return

	def _convertChunk(self, raw):
		"""Converts one captured buffer to 16-bit stereo PCM, from whatever
		the device's shared-mode mix format actually was (commonly 32-bit
		float, possibly more than 2 channels, but some virtual audio
		devices use plain integer PCM instead)."""
		srcCh = self._srcChannels
		if self._srcIsFloat:
			floats = array.array("f")
			floats.frombytes(raw)
			frameCount = len(floats) // srcCh
			out = array.array("h", bytes(frameCount * self.OUT_CHANNELS * self.OUT_SAMPWIDTH))
			for i in range(frameCount):
				base = i * srcCh
				if srcCh >= 2:
					left, right = floats[base], floats[base + 1]
				else:
					left = right = floats[base]
				out[i * 2] = _clampFloatToInt16(left)
				out[i * 2 + 1] = _clampFloatToInt16(right)
			return out.tobytes()
		elif self._srcSampwidth == 2:
			ints = array.array("h")
			ints.frombytes(raw)
			frameCount = len(ints) // srcCh
			out = array.array("h", bytes(frameCount * self.OUT_CHANNELS * self.OUT_SAMPWIDTH))
			for i in range(frameCount):
				base = i * srcCh
				if srcCh >= 2:
					left, right = ints[base], ints[base + 1]
				else:
					left = right = ints[base]
				out[i * 2] = left
				out[i * 2 + 1] = right
			return out.tobytes()
		elif self._srcSampwidth == 4:
			# 32-bit integer PCM - common on virtual audio cables (VB-Cable,
			# VoiceMeeter, and similar) that don't use the float mix format
			# most physical sound cards default to. Taking the high 16 bits
			# of each sample scales it the same way a native 16-bit
			# recording would be.
			ints = array.array("i")
			ints.frombytes(raw)
			frameCount = len(ints) // srcCh
			out = array.array("h", bytes(frameCount * self.OUT_CHANNELS * self.OUT_SAMPWIDTH))
			for i in range(frameCount):
				base = i * srcCh
				if srcCh >= 2:
					left, right = ints[base], ints[base + 1]
				else:
					left = right = ints[base]
				out[i * 2] = max(-32768, min(32767, left >> 16))
				out[i * 2 + 1] = max(-32768, min(32767, right >> 16))
			return out.tobytes()
		else:
			# Genuinely unusual sample format (e.g. 24-bit packed int):
			# skip rather than risk misinterpreting raw bytes as audio.
			return b""

	def stop(self):
		if self._client is None:
			return b""
		if getattr(self, "_processLoopbackMode", False):
			self._plStopEvent.set()
			self._plStartEvent.set()  # unblock worker if still waiting to start
			if self._plThread is not None:
				self._plThread.join(timeout=5.0)
			self._capturing = False
			self._client = None
			self._captureClient = None
			with self._plLock:
				data = b"".join(self._chunks)
				self._chunks = []
			return data
		try:
			self._client.Stop()
		except Exception:
			pass
		self.poll()
		self._teardown()
		return b"".join(self._chunks)

	def abort(self):
		if self._client is None:
			return
		if getattr(self, "_processLoopbackMode", False):
			self._plStopEvent.set()
			self._plStartEvent.set()
			if self._plThread is not None:
				self._plThread.join(timeout=3.0)
			self._capturing = False
			self._client = None
			self._captureClient = None
			self._chunks = []
			return
		try:
			self._client.Stop()
		except Exception:
			pass
		self._teardown()

	def _teardown(self):
		self._captureClient = None
		self._client = None
		self._device = None
		self._enumerator = None
		# Deliberately not calling comtypes.CoUninitialize() here: NVDA's
		# main thread already has its own COM lifetime, initialized before
		# this code ever runs and expected to stay that way for as long as
		# NVDA is alive. Un-initializing it out from under NVDA - possible
		# if our earlier CoInitialize() call was a no-op because the
		# thread was already initialized in a different apartment mode -
		# is exactly the kind of thing that causes recording to fail
		# intermittently rather than consistently.


class _WAVEFORMATEX_FULL(ctypes.Structure):
	_fields_ = [
		("wFormatTag", ctypes.c_ushort),
		("nChannels", ctypes.c_ushort),
		("nSamplesPerSec", ctypes.c_uint32),
		("nAvgBytesPerSec", ctypes.c_uint32),
		("nBlockAlign", ctypes.c_ushort),
		("wBitsPerSample", ctypes.c_ushort),
		("cbSize", ctypes.c_ushort),
	]


class _WAVEFORMATEXTENSIBLE_FULL(ctypes.Structure):
	"""WAVEFORMATEXTENSIBLE, with the SubFormat GUID reduced to just its
	first 4 bytes (the part that actually varies between the PCM and
	IEEE-float subtypes we care about) rather than needing a full GUID
	type - keeps this struct definable with no comtypes dependency."""
	_fields_ = [
		("wFormatTag", ctypes.c_ushort),
		("nChannels", ctypes.c_ushort),
		("nSamplesPerSec", ctypes.c_uint32),
		("nAvgBytesPerSec", ctypes.c_uint32),
		("nBlockAlign", ctypes.c_ushort),
		("wBitsPerSample", ctypes.c_ushort),
		("cbSize", ctypes.c_ushort),
		("wValidBitsPerSample", ctypes.c_ushort),
		("dwChannelMask", ctypes.c_uint32),
		("subFormatTag", ctypes.c_uint32),
		("_subFormatRest", ctypes.c_ubyte * 12),
	]


def _listOutputDevices():
	"""Returns (deviceId, name) pairs for playback devices computer audio
	can be captured from - deviceId is None for the system default, or a
	stable ID comtypes/WASAPI can look up later. Always includes the
	default entry so the control using this list is never empty.

	Friendly names via IPropertyStore were removed: that COM wrapper's
	pointers access-violated on release during Python GC. Labels are a
	short stable form derived from the device ID instead."""
	devices = [(None, _("System default"))]
	if comtypes is None:
		return devices
	try:
		recorder = _LoopbackRecorder()
		recorder._buildInterfaces()
		try:
			comtypes.CoInitialize()
		except Exception:
			pass
		enumerator = comtypes.CoCreateInstance(
			_LoopbackRecorder.CLSID_MMDeviceEnumerator,
			interface=_LoopbackRecorder._IMMDeviceEnumerator,
			clsctx=comtypes.CLSCTX_ALL,
		)
		if _isNullPtr(enumerator):
			return devices
		eRender = 0
		DEVICE_STATE_ACTIVE = 0x1
		collection = enumerator.EnumAudioEndpoints(eRender, DEVICE_STATE_ACTIVE)
		if _isNullPtr(collection):
			return devices
		count = _asInt(collection.GetCount())
		for i in range(count):
			try:
				device = collection.Item(i)
				if _isNullPtr(device):
					continue
				# GetId allocates a string with CoTaskMemAlloc. comtypes may
				# hand us a Python str (already freed) or a raw c_wchar_p;
				# free only when we still have a native pointer.
				rawId = device.GetId()
				devId = None
				needFree = False
				try:
					if isinstance(rawId, str):
						devId = rawId
					elif hasattr(rawId, "value"):
						devId = rawId.value
						needFree = True
					elif rawId:
						devId = ctypes.wstring_at(rawId) if not isinstance(rawId, str) else rawId
						needFree = True
				finally:
					if needFree and rawId:
						try:
							ptr = rawId if isinstance(rawId, int) else getattr(rawId, "value", rawId)
							if ptr:
								ctypes.windll.ole32.CoTaskMemFree(ptr)
						except Exception:
							pass
				if not devId:
					continue
				# Short label: last GUID segment of the endpoint ID, if present.
				# Full IDs look like {0.0.0.00000000}.{xxxxxxxx-...}; the
				# trailing GUID is unique enough for the choice list.
				short = devId
				if "}" in devId:
					parts = devId.split("}")
					if len(parts) >= 2 and parts[-2]:
						short = parts[-2].split("{")[-1] or devId
				name = _("Playback device {n} ({id})").format(n=i + 1, id=short[:13])
				devices.append((devId, name))
			except Exception as e:
				log.error("Cloud Uploader: could not read a playback device's details: %s" % e)
	except Exception as e:
		log.error("Cloud Uploader: could not enumerate playback devices: %s" % e)
	return devices


def _clampFloatToInt16(v):
	iv = int(v * 32768.0)
	if iv > 32767:
		return 32767
	if iv < -32768:
		return -32768
	return iv


def _resamplePcm16(data, channels, fromRate, toRate):
	"""Lines up two independently captured tracks (microphone and computer
	audio) to a common rate before mixing them into one file. Recordings
	kept as separate tracks are never resampled, so their original
	quality is untouched. Uses audioop's C-level rate converter when
	available - orders of magnitude faster than resampling in a Python
	loop - falling back to simple linear interpolation only if audioop
	is missing."""
	if fromRate == toRate or not data:
		return bytearray(data)
	if audioop is not None:
		trimmed = bytes(data[:len(data) - (len(data) % (2 * channels))])
		converted, _state = audioop.ratecv(trimmed, 2, channels, fromRate, toRate, None)
		return bytearray(converted)
	samples = array.array("h")
	samples.frombytes(bytes(data[:len(data) - (len(data) % (2 * channels))]))
	frameCount = len(samples) // channels
	if frameCount == 0:
		return bytearray()
	ratio = fromRate / float(toRate)
	outFrameCount = max(1, int(frameCount / ratio))
	out = array.array("h", bytes(outFrameCount * channels * 2))
	for i in range(outFrameCount):
		srcPos = i * ratio
		srcIdx = int(srcPos)
		frac = srcPos - srcIdx
		nextIdx = min(srcIdx + 1, frameCount - 1)
		for ch in range(channels):
			a = samples[srcIdx * channels + ch]
			b = samples[nextIdx * channels + ch]
			out[i * channels + ch] = int(a + (b - a) * frac)
	return bytearray(out.tobytes())


def _toStereo16(data, channels):
	"""Upmixes mono 16-bit PCM to stereo by duplicating the single channel;
	returns stereo data unchanged. Used to bring a mono microphone track
	up to stereo when mixing it with computer audio, which is always kept
	stereo. Uses audioop.tostereo (C-level) when available."""
	if channels == 2:
		return bytearray(data)
	if channels != 1:
		return bytearray(data)
	trimmed = bytes(data[:len(data) - (len(data) % 2)])
	if audioop is not None:
		return bytearray(audioop.tostereo(trimmed, 2, 1, 1))
	samples = array.array("h")
	samples.frombytes(trimmed)
	out = array.array("h", bytes(len(samples) * 2 * 2))
	for i, v in enumerate(samples):
		out[i * 2] = v
		out[i * 2 + 1] = v
	return bytearray(out.tobytes())


def _processCapturedAudio(
	micRaw, micChannels, micSampwidth, micRate,
	sysRaw, sysRate, sourceMode, separate,
	outPath, micPath, sysPath, startClockOffset,
	micWallDuration=None, sysWallDuration=None,
):
	"""Aligns dual-source tracks, mixes at 0 dB, writes WAV file(s), and
	returns a dict of buffers/params for the record dialog (or background
	recording hand-off). Raises on failure."""
	micData = bytearray(micRaw) if micRaw is not None else None
	sysData = bytearray(sysRaw) if sysRaw is not None else None
	if micData is not None and sysData is not None:
		micFrame = micChannels * micSampwidth
		sysFrame = 4  # stereo 16-bit
		# Use the gap actually measured between the two startCapture()
		# calls, not one inferred from recorded length.
		diff = startClockOffset
		if diff > 0.0005:
			drop = int(diff * micRate) * micFrame
			if 0 < drop < len(micData):
				micData = micData[drop:]
		elif diff < -0.0005:
			drop = int((-diff) * sysRate) * sysFrame
			if 0 < drop < len(sysData):
				sysData = sysData[drop:]
	mixBaseMic, mixBaseSys, current, channels, mixRate = _buildMix(
		micData, micChannels, micRate, sysData, sysRate, 0.0, 0.0
	)
	_removeIfExists(outPath)
	_writeWavRaw(outPath, current, channels, 2, mixRate)
	if sourceMode == "both" and separate:
		if micData is not None:
			_removeIfExists(micPath)
			_writeWavRaw(micPath, micData, micChannels, micSampwidth, micRate)
		if sysData is not None:
			_removeIfExists(sysPath)
			_writeWavRaw(sysPath, sysData, 2, 2, sysRate)
	return {
		"micData": micData,
		"micChannels": micChannels,
		"micSampwidth": micSampwidth,
		"micRate": micRate,
		"sysData": sysData,
		"sysRate": sysRate,
		"mixBaseMic": mixBaseMic,
		"mixBaseSys": mixBaseSys,
		"current": current,
		"channels": channels,
		"mixRate": mixRate,
		"sourceMode": sourceMode,
		"separate": separate,
		"outPath": outPath,
		"micPath": micPath,
		"sysPath": sysPath,
	}


def _buildMix(micData, micChannels, micRate, sysData, sysRate, micGainDb, sysGainDb, micBase=None, sysBase=None):
	"""Builds (or reuses) pre-resampled stereo bases and returns
	(micBase, sysBase, mixedCurrent, channels, mixRate).
	When both tracks exist, bases are stereo PCM at mixRate without gain;
	volume changes can then skip resampling."""
	if micData is not None and sysData is not None:
		mixRate = sysRate or micRate
		if micBase is None:
			micBase = _toStereo16(micData, micChannels)
			if micRate != mixRate:
				micBase = _resamplePcm16(micBase, 2, micRate, mixRate)
		if sysBase is None:
			sysBase = bytearray(sysData)
			if sysRate != mixRate:
				sysBase = _resamplePcm16(sysBase, 2, sysRate, mixRate)
		micGained = _applyGainDb(micBase, 2, micGainDb)
		sysGained = _applyGainDb(sysBase, 2, sysGainDb)
		current = _mixStereoTracks(micGained, sysGained)
		return micBase, sysBase, current, 2, mixRate
	if micData is not None:
		return None, None, bytearray(micData), micChannels, micRate
	if sysData is not None:
		return None, None, bytearray(sysData), 2, sysRate
	return None, None, bytearray(), 2, 44100


def _mixStereoTracks(dataA, dataB):
	"""Sums two 16-bit stereo PCM buffers sample-by-sample, clipping on
	overflow, padding the shorter one with silence so both tracks stay
	aligned in time rather than one abruptly cutting out. Uses
	audioop.add (C-level, and already clips on overflow) when available."""
	trimmedA = bytes(dataA[:len(dataA) - (len(dataA) % 2)])
	trimmedB = bytes(dataB[:len(dataB) - (len(dataB) % 2)])
	length = max(len(trimmedA), len(trimmedB))
	if audioop is not None:
		trimmedA = trimmedA + b"\x00" * (length - len(trimmedA))
		trimmedB = trimmedB + b"\x00" * (length - len(trimmedB))
		return bytearray(audioop.add(trimmedA, trimmedB, 2))
	a = array.array("h")
	a.frombytes(trimmedA)
	b = array.array("h")
	b.frombytes(trimmedB)
	out = array.array("h", bytes(length))
	for i in range(length // 2):
		va = a[i] if i < len(a) else 0
		vb = b[i] if i < len(b) else 0
		s = va + vb
		if s > 32767:
			s = 32767
		elif s < -32768:
			s = -32768
		out[i] = s
	return bytearray(out.tobytes())


def _applyGainDb(data, sampwidth, dbChange):
	"""Multiplies every sample by the linear factor equivalent to dbChange
	decibels, clipping instead of wrapping on overflow. Uses the stdlib
	audioop module (fast, C-level) when available, falling back to a plain
	Python loop otherwise."""
	factor = 10 ** (dbChange / 20.0)
	if audioop is not None:
		return bytearray(audioop.mul(bytes(data), sampwidth, factor))
	out = bytearray(len(data))
	maxVal = (1 << (8 * sampwidth - 1)) - 1
	minVal = -(1 << (8 * sampwidth - 1))
	for i in range(0, len(data) - sampwidth + 1, sampwidth):
		v = int.from_bytes(data[i:i + sampwidth], "little", signed=True)
		v = max(minVal, min(maxVal, int(v * factor)))
		out[i:i + sampwidth] = v.to_bytes(sampwidth, "little", signed=True)
	return out


def _normalizeGainDb(data, sampwidth, targetPeakRatio=0.98):
	"""Returns the dB gain needed to bring the loudest sample up to
	targetPeakRatio of full scale (the most a recording can be boosted
	without clipping), or 0 if it's already there or the clip is silent."""
	if audioop is not None:
		peak = audioop.max(bytes(data), sampwidth)
	else:
		peak = 0
		for i in range(0, len(data) - sampwidth + 1, sampwidth):
			v = abs(int.from_bytes(data[i:i + sampwidth], "little", signed=True))
			if v > peak:
				peak = v
	if peak <= 0:
		return 0.0
	maxVal = (1 << (8 * sampwidth - 1)) - 1
	target = maxVal * targetPeakRatio
	if peak >= target:
		return 0.0
	return 20 * math.log10(target / peak)


def _removeSilence(data, channels, sampwidth, framerate, thresholdRatio=0.15, minSilenceMs=600, keepPaddingMs=250, windowMs=20):
	"""Trims silence from a recording: leading/trailing silence is cut
	entirely, long internal gaps are shortened to a natural-sounding
	length rather than removed, and short pauses are left alone. Returns
	the new audio and how many seconds were removed.

	Loudness is measured via RMS per window, not peak, and the threshold
	comes from a high percentile of those RMS values rather than the
	recording's absolute peak - a single loud sample (click, pop, mic
	bump) no longer makes a whole window, or the whole recording's
	reference level, look "loud", which was causing real silence to be
	missed throughout."""
	frameSize = channels * sampwidth
	totalFrames = len(data) // frameSize
	if totalFrames == 0:
		return bytearray(data), 0.0
	windowFrames = max(1, int(framerate * windowMs / 1000.0))
	windowBytes = windowFrames * frameSize

	windowRms = []
	for offset in range(0, len(data), windowBytes):
		chunk = bytes(data[offset:offset + windowBytes])
		if not chunk or len(chunk) < sampwidth:
			break
		if audioop is not None:
			windowRms.append(audioop.rms(chunk, sampwidth))
		else:
			total = 0
			count = 0
			for i in range(0, len(chunk) - sampwidth + 1, sampwidth):
				v = int.from_bytes(chunk[i:i + sampwidth], "little", signed=True)
				total += v * v
				count += 1
			windowRms.append(int((total / count) ** 0.5) if count else 0)
	if not windowRms:
		return bytearray(data), 0.0

	sortedRms = sorted(windowRms)
	loudRef = sortedRms[int(0.95 * (len(sortedRms) - 1))]
	if loudRef <= 0:
		return bytearray(data), 0.0
	threshold = max(1, int(loudRef * thresholdRatio))
	loudFlags = [r >= threshold for r in windowRms]

	# Smooth out brief noise blips (shorter than ~60ms) that are surrounded
	# by silence, so a pop or click doesn't fragment one long silence into
	# many short ones that individually never reach the minimum length
	# needed to be trimmed.
	minLoudRun = max(1, int(60 / windowMs))
	i = 0
	n = len(loudFlags)
	while i < n:
		if loudFlags[i]:
			j = i
			while j < n and loudFlags[j]:
				j += 1
			if j - i < minLoudRun:
				for k in range(i, j):
					loudFlags[k] = False
			i = j
		else:
			i += 1

	runs = []
	curVal = loudFlags[0]
	runStart = 0
	for i in range(1, len(loudFlags)):
		if loudFlags[i] != curVal:
			runs.append((curVal, runStart, i))
			runStart = i
			curVal = loudFlags[i]
	runs.append((curVal, runStart, len(loudFlags)))

	minSilenceWindows = max(1, int(minSilenceMs / windowMs))
	minEdgeSilenceWindows = max(1, int(150 / windowMs))
	keepPaddingWindows = max(0, int(keepPaddingMs / windowMs))
	keepRanges = []
	removedFrames = 0
	for idx, (isLoud, startW, endW) in enumerate(runs):
		startFrame = startW * windowFrames
		endFrame = min(totalFrames, endW * windowFrames)
		if isLoud:
			keepRanges.append((startFrame, endFrame))
			continue
		runLenWindows = endW - startW
		isEdge = idx == 0 or idx == len(runs) - 1
		if isEdge:
			if runLenWindows < minEdgeSilenceWindows:
				keepRanges.append((startFrame, endFrame))
			else:
				removedFrames += endFrame - startFrame
			continue
		if runLenWindows < minSilenceWindows:
			keepRanges.append((startFrame, endFrame))
			continue
		keepWindows = min(runLenWindows, keepPaddingWindows)
		if keepWindows <= 0:
			removedFrames += endFrame - startFrame
			continue
		halfWindows = keepWindows // 2
		keepEndFrame = min(endFrame, startFrame + halfWindows * windowFrames)
		keepRanges.append((startFrame, keepEndFrame))
		tailStartFrame = max(keepEndFrame, endFrame - (keepWindows - halfWindows) * windowFrames)
		if tailStartFrame < endFrame:
			keepRanges.append((tailStartFrame, endFrame))
		removedFrames += (endFrame - startFrame) - (keepEndFrame - startFrame) - (endFrame - tailStartFrame)

	newData = bytearray()
	for start, end in keepRanges:
		newData.extend(data[start * frameSize:end * frameSize])
	return newData, removedFrames / float(framerate)


def _muteSilence(data, channels, sampwidth, framerate, thresholdRatio=0.15, minSilenceMs=600, keepPaddingMs=250, windowMs=20):
	"""Same silence detection as _removeSilence, but instead of cutting
	silent stretches out, it zeroes them in place - the clip's length
	(and therefore its timing) never changes. Used when a microphone
	track was recorded alongside computer audio, where trimming the
	microphone would pull it out of sync with the other track."""
	frameSize = channels * sampwidth
	totalFrames = len(data) // frameSize
	if totalFrames == 0:
		return bytearray(data), 0.0
	windowFrames = max(1, int(framerate * windowMs / 1000.0))
	windowBytes = windowFrames * frameSize

	windowRms = []
	for offset in range(0, len(data), windowBytes):
		chunk = bytes(data[offset:offset + windowBytes])
		if not chunk or len(chunk) < sampwidth:
			break
		if audioop is not None:
			windowRms.append(audioop.rms(chunk, sampwidth))
		else:
			total = 0
			count = 0
			for i in range(0, len(chunk) - sampwidth + 1, sampwidth):
				v = int.from_bytes(chunk[i:i + sampwidth], "little", signed=True)
				total += v * v
				count += 1
			windowRms.append(int((total / count) ** 0.5) if count else 0)
	if not windowRms:
		return bytearray(data), 0.0

	sortedRms = sorted(windowRms)
	loudRef = sortedRms[int(0.95 * (len(sortedRms) - 1))]
	if loudRef <= 0:
		return bytearray(data), 0.0
	threshold = max(1, int(loudRef * thresholdRatio))
	loudFlags = [r >= threshold for r in windowRms]

	minLoudRun = max(1, int(60 / windowMs))
	i = 0
	n = len(loudFlags)
	while i < n:
		if loudFlags[i]:
			j = i
			while j < n and loudFlags[j]:
				j += 1
			if j - i < minLoudRun:
				for k in range(i, j):
					loudFlags[k] = False
			i = j
		else:
			i += 1

	runs = []
	curVal = loudFlags[0]
	runStart = 0
	for i in range(1, len(loudFlags)):
		if loudFlags[i] != curVal:
			runs.append((curVal, runStart, i))
			runStart = i
			curVal = loudFlags[i]
	runs.append((curVal, runStart, len(loudFlags)))

	minSilenceWindows = max(1, int(minSilenceMs / windowMs))
	minEdgeSilenceWindows = max(1, int(150 / windowMs))
	keepPaddingWindows = max(0, int(keepPaddingMs / windowMs))
	newData = bytearray(data)
	mutedFrames = 0
	for idx, (isLoud, startW, endW) in enumerate(runs):
		if isLoud:
			continue
		startFrame = startW * windowFrames
		endFrame = min(totalFrames, endW * windowFrames)
		runLenWindows = endW - startW
		isEdge = idx == 0 or idx == len(runs) - 1
		if isEdge:
			if runLenWindows < minEdgeSilenceWindows:
				continue
			muteStart, muteEnd = startFrame, endFrame
		else:
			if runLenWindows < minSilenceWindows:
				continue
			keepWindows = min(runLenWindows, keepPaddingWindows)
			halfWindows = keepWindows // 2
			muteStart = min(endFrame, startFrame + halfWindows * windowFrames)
			muteEnd = max(muteStart, endFrame - (keepWindows - halfWindows) * windowFrames)
		if muteEnd > muteStart:
			newData[muteStart * frameSize:muteEnd * frameSize] = bytes((muteEnd - muteStart) * frameSize)
			mutedFrames += muteEnd - muteStart
	return newData, mutedFrames / float(framerate)


NOISE_REDUCTION_NR_LEVELS = {
	"light": 12,
	"medium": 20,
	"aggressive": 35,
}

# How far above the recording's own measured noise floor to set ffmpeg's
# nf (noise floor) parameter. afftdn barely reduces anything if nf is left
# at its default (-50dB) on a typical mic recording, whose real noise
# floor is often well above that - so nf has to be derived from the
# actual recording, not guessed. The margin is what sensitivity controls.
NOISE_REDUCTION_NF_MARGIN_DB = {
	"light": -6.0,
	"medium": 2.0,
	"aggressive": 9.0,
}


def _estimateNoiseFloorDb(data, channels, sampwidth, framerate, windowMs=20):
	"""Estimates the recording's background noise level in dBFS from the
	quietest ~15% of short windows - the same idea _removeSilence uses to
	spot gaps, just turned into a level instead of a set of time ranges.
	Uses audioop (C-level) so it's cheap even on long recordings. Used to
	tell ffmpeg's afftdn filter roughly where this specific recording's
	noise floor actually sits, since its default assumption is usually
	too conservative for a typical mic."""
	if audioop is None or sampwidth != 2:
		return -50.0
	frameSize = channels * sampwidth
	windowBytes = max(frameSize, int(framerate * windowMs / 1000.0) * frameSize)
	rmsValues = []
	for offset in range(0, len(data) - windowBytes + 1, windowBytes):
		chunk = bytes(data[offset:offset + windowBytes])
		if len(chunk) < sampwidth:
			break
		rmsValues.append(audioop.rms(chunk, sampwidth))
	if not rmsValues:
		return -50.0
	sortedRms = sorted(rmsValues)
	quietCount = max(1, int(len(sortedRms) * 0.15))
	quietAvg = sum(sortedRms[:quietCount]) / quietCount
	if quietAvg <= 0:
		return -50.0
	return 20 * math.log10(quietAvg / 32768.0)


def _denoiseWithFfmpeg(ffmpegPath, wavPath, outPath, nrLevel, nfDb):
	"""Runs ffmpeg's afftdn (adaptive FFT noise reduction) on wavPath,
	writing to outPath. Same spectral-subtraction idea as _reduceNoise
	below, but via ffmpeg's compiled C code instead of a pure-Python FFT
	loop, so it finishes in about the time it takes to read the file.
	nfDb should come from _estimateNoiseFloorDb - afftdn's own default
	is usually too conservative. Used when ffmpeg is available; falls
	back to _reduceNoise otherwise."""
	nfDb = max(-80.0, min(-20.0, nfDb))
	args = [
		ffmpegPath, "-y", "-i", wavPath,
		"-af", "afftdn=nr=%d:nf=%.1f:nt=w" % (nrLevel, nfDb),
		outPath,
	]
	result = _runFfmpeg(args)
	if result.returncode != 0 or not os.path.exists(outPath):
		raise Exception((result.stdout or b"").decode("utf-8", errors="replace")[-300:])


def _estimateNoiseReductionDb(beforeData, afterData, channels, sampwidth, framerate, windowMs=20):
	"""Cheap RMS-based estimate of how much a noise-reduction pass
	lowered the noise floor, for the status message. Finds the quietest
	~15% of windows in the original audio (the same idea _removeSilence
	uses to spot gaps) and compares their average RMS before and after.
	Uses audioop (C-level) throughout, so unlike the pure-Python spectral
	analysis this stays fast regardless of how the noise reduction itself
	was done."""
	if audioop is None:
		return 0.0
	frameSize = channels * sampwidth
	windowBytes = max(frameSize, int(framerate * windowMs / 1000.0) * frameSize)
	length = min(len(beforeData), len(afterData))
	beforeRms = []
	afterRms = []
	for offset in range(0, length - windowBytes + 1, windowBytes):
		beforeChunk = bytes(beforeData[offset:offset + windowBytes])
		afterChunk = bytes(afterData[offset:offset + windowBytes])
		if len(beforeChunk) < sampwidth or len(afterChunk) < sampwidth:
			break
		beforeRms.append(audioop.rms(beforeChunk, sampwidth))
		afterRms.append(audioop.rms(afterChunk, sampwidth))
	if not beforeRms:
		return 0.0
	quietCount = max(1, int(len(beforeRms) * 0.15))
	quietIdx = sorted(range(len(beforeRms)), key=lambda i: beforeRms[i])[:quietCount]
	beforeAvg = sum(beforeRms[i] for i in quietIdx) / len(quietIdx)
	afterAvg = sum(afterRms[i] for i in quietIdx) / len(quietIdx)
	if beforeAvg <= 0 or afterAvg <= 0:
		return 0.0
	return 20 * math.log10(beforeAvg / afterAvg)


NOISE_REDUCTION_PRESETS = {
	"light": dict(oversubtraction=1.3, spectralFloor=0.25),
	"medium": dict(oversubtraction=2.0, spectralFloor=0.12),
	"aggressive": dict(oversubtraction=3.2, spectralFloor=0.04),
}

_NR_FRAME_SIZE = 1024
_NR_HOP = _NR_FRAME_SIZE // 2


def _periodicHann(n):
	"""A Hann window that sums to exactly 1.0 when overlap-added at 50%
	hop, so short-time frames can be reconstructed by simple addition
	without a separate normalization pass."""
	return [0.5 - 0.5 * math.cos(2 * math.pi * i / n) for i in range(n)]


def _fftInPlace(a):
	"""Iterative radix-2 Cooley-Tukey FFT. len(a) must be a power of two.
	Mutates and returns the list of complex numbers passed in."""
	n = len(a)
	j = 0
	for i in range(1, n):
		bit = n >> 1
		while j & bit:
			j ^= bit
			bit >>= 1
		j ^= bit
		if i < j:
			a[i], a[j] = a[j], a[i]
	length = 2
	while length <= n:
		half = length // 2
		ang = -2 * math.pi / length
		wlen = complex(math.cos(ang), math.sin(ang))
		for i in range(0, n, length):
			w = complex(1.0, 0.0)
			for k in range(i, i + half):
				u = a[k]
				v = a[k + half] * w
				a[k] = u + v
				a[k + half] = u - v
				w *= wlen
		length <<= 1
	return a


def _ifftInPlace(a):
	n = len(a)
	for i in range(n):
		a[i] = a[i].conjugate()
	_fftInPlace(a)
	for i in range(n):
		a[i] = a[i].conjugate() / n
	return a


def _reduceNoise(data, channels, sampwidth, framerate, oversubtraction=2.0, spectralFloor=0.12):
	"""Reduces steady background noise (hiss, hum, fan/AC rumble) via
	frequency-domain spectral subtraction. The recording is split into
	overlapping windows, a noise profile is estimated from the quietest
	~15% of them, and that profile is subtracted from every window's
	magnitude spectrum (keeping the original phase) before rebuilding.

	Unlike silence removal, nothing is cut: the noise floor drops
	everywhere, including under speech, and length is unchanged. Returns
	the processed audio and the average noise-floor reduction in dB
	(0.0 if nothing could be estimated)."""
	if sampwidth != 2:
		# This add-on's recorder only ever produces 16-bit audio; guard
		# rather than risk misinterpreting sample width elsewhere.
		return bytearray(data), 0.0
	frameSize = _NR_FRAME_SIZE
	hop = _NR_HOP
	totalSamples = len(data) // sampwidth
	totalFrames = totalSamples // channels
	if totalFrames < frameSize:
		return bytearray(data), 0.0

	allSamples = array.array("h")
	allSamples.frombytes(bytes(data[:totalFrames * channels * sampwidth]))

	window = _periodicHann(frameSize)
	numBins = frameSize // 2 + 1
	half = frameSize // 2

	channelOutputs = []
	totalReductionDb = 0.0
	reductionSamples = 0

	for ch in range(channels):
		samples = [allSamples[i * channels + ch] / 32768.0 for i in range(totalFrames)]

		hopStarts = list(range(0, totalFrames - frameSize + 1, hop))
		if not hopStarts:
			hopStarts = [0]
		elif hopStarts[-1] + frameSize < totalFrames:
			hopStarts.append(totalFrames - frameSize)

		# First pass: analyse every frame's spectrum and loudness.
		spectra = []
		rmsValues = []
		for start in hopStarts:
			frame = [samples[start + i] * window[i] for i in range(frameSize)]
			spectra.append(_fftInPlace([complex(v, 0.0) for v in frame]))
			energy = sum(v * v for v in frame)
			rmsValues.append((energy / frameSize) ** 0.5)

		sortedRms = sorted(rmsValues)
		if sortedRms[-1] <= 0.0:
			# Silent channel - nothing to reduce.
			channelOutputs.append(samples)
			continue
		quietCount = max(1, int(len(rmsValues) * 0.15))
		quietThreshold = sortedRms[quietCount - 1]
		noiseIndices = [i for i, r in enumerate(rmsValues) if r <= quietThreshold]
		if not noiseIndices:
			noiseIndices = [rmsValues.index(sortedRms[0])]

		noiseProfile = [0.0] * numBins
		for idx in noiseIndices:
			spec = spectra[idx]
			for b in range(numBins):
				noiseProfile[b] += abs(spec[b])
		noiseProfile = [v / len(noiseIndices) for v in noiseProfile]

		# Second pass: subtract the noise profile from every frame's
		# magnitude, keep the original phase, and overlap-add the result
		# back into the output. The periodic Hann window sums to exactly
		# 1 across 50%-overlapped frames, so plain addition reconstructs
		# the signal correctly without extra normalization.
		output = [0.0] * totalFrames
		for frameIdx, start in enumerate(hopStarts):
			spec = spectra[frameIdx]
			newSpec = [0j] * frameSize
			for b in range(numBins):
				mag = abs(spec[b])
				phase = cmath.phase(spec[b])
				reduced = mag - oversubtraction * noiseProfile[b]
				floor = spectralFloor * mag
				newMag = reduced if reduced > floor else floor
				newSpec[b] = cmath.rect(newMag, phase)
			for b in range(1, half):
				newSpec[frameSize - b] = newSpec[b].conjugate()
			timeFrame = _ifftInPlace(newSpec)
			for i in range(frameSize):
				output[start + i] += timeFrame[i].real

		# Track how much the average level of the noise windows actually
		# dropped, for the status message.
		beforeRms = sum(rmsValues[i] for i in noiseIndices) / len(noiseIndices)
		afterEnergy = 0.0
		for idx in noiseIndices:
			start = hopStarts[idx]
			afterEnergy += sum((output[start + i] * window[i]) ** 2 for i in range(frameSize))
		afterRms = (afterEnergy / (len(noiseIndices) * frameSize)) ** 0.5
		if beforeRms > 0 and afterRms > 0:
			totalReductionDb += 20 * math.log10(beforeRms / afterRms)
			reductionSamples += 1
		elif beforeRms > 0:
			totalReductionDb += 40.0
			reductionSamples += 1

		channelOutputs.append(output)

	outByteLen = totalFrames * channels * sampwidth
	outSamples = array.array("h", bytes(outByteLen))
	for i in range(totalFrames):
		for ch in range(channels):
			v = channelOutputs[ch][i]
			iv = int(v * 32768.0)
			if iv > 32767:
				iv = 32767
			elif iv < -32768:
				iv = -32768
			outSamples[i * channels + ch] = iv

	avgReductionDb = (totalReductionDb / reductionSamples) if reductionSamples else 0.0
	return bytearray(outSamples.tobytes()), avgReductionDb


def _loadHistory():
	path = _getHistoryFilePath()
	try:
		with open(path, "r", encoding="utf-8") as f:
			data = json.load(f)
		if isinstance(data, list):
			return data
	except FileNotFoundError:
		pass
	except Exception:
		log.error("Cloud Uploader: could not read link history")
	return []


def _getMaxHistoryEntries():
	try:
		return config.conf["cloudUploader"]["maxHistoryEntries"]
	except Exception:
		return HISTORY_MAX_ENTRIES_DEFAULT


def _saveHistory(history):
	try:
		with open(_getHistoryFilePath(), "w", encoding="utf-8") as f:
			json.dump(history[:_getMaxHistoryEntries()], f)
	except Exception:
		log.error("Cloud Uploader: could not save link history")


def _pruneExpired(history):
	now = datetime.datetime.now()
	kept = []
	for entry in history:
		try:
			if datetime.datetime.fromisoformat(entry["expiresAt"]) > now:
				kept.append(entry)
		except Exception:
			kept.append(entry)
	return kept


def _formatSince(pastIso, now):
	try:
		seconds = (now - datetime.datetime.fromisoformat(pastIso)).total_seconds()
	except Exception:
		return ""
	if seconds < 60:
		return _("just now")
	minutes = int(seconds // 60)
	if minutes < 60:
		return _("{n} min ago").format(n=minutes)
	hours = int(minutes // 60)
	if hours < 24:
		return _("{n} h ago").format(n=hours)
	days = int(hours // 24)
	return _("{n} d ago").format(n=days)


def _formatUntil(futureIso, now):
	try:
		seconds = (datetime.datetime.fromisoformat(futureIso) - now).total_seconds()
	except Exception:
		return ""
	if seconds <= 0:
		return _("expired")
	minutes = max(1, int(seconds // 60))
	if minutes < 60:
		return _("in {n} min").format(n=minutes)
	hours = int(minutes // 60)
	if hours < 24:
		return _("in {n} h").format(n=hours)
	days = int(hours // 24)
	return _("in {n} d").format(n=days)


class UploadCancelledError(Exception):
	pass


class _YouTubeConversionError(Exception):
	"""The YouTube audio downloaded fine, but converting it to MP3
	with ffmpeg failed. Kept separate from a download failure so the
	error dialog can say what actually went wrong."""
	pass


class _CancelToken(object):
	"""Wraps a threading.Event, but also forcibly aborts whatever HTTP
	connection is currently registered with it the moment cancellation is
	requested. Without this, clicking Cancel while a request is blocked
	waiting on the server (e.g. inside getresponse(), after the whole file
	has already been sent) does nothing until the socket timeout expires,
	since nothing in that wait loop ever rechecks the cancel flag."""

	def __init__(self):
		self._event = threading.Event()
		self._lock = threading.Lock()
		self._conn = None

	def is_set(self):
		return self._event.is_set()

	def set(self):
		self._event.set()
		with self._lock:
			conn = self._conn
		if conn is not None:
			sock = getattr(conn, "sock", None)
			if sock is not None:
				try:
					sock.shutdown(socket.SHUT_RDWR)
				except Exception:
					pass
			try:
				conn.close()
			except Exception:
				pass

	def registerConnection(self, conn):
		with self._lock:
			self._conn = conn

	def clearConnection(self):
		with self._lock:
			self._conn = None


class _CancellableHTTPSConnection(http.client.HTTPSConnection):
	"""An HTTPSConnection with a pollable, cancellable connect() step,
	so cancelEvent can abort a connection attempt in progress."""

	def __init__(self, host, cancelEvent, connectTimeout=10, pollInterval=0.3, **kwargs):
		super().__init__(host, **kwargs)
		self._cancelToken = cancelEvent
		self._connectTimeout = connectTimeout
		self._pollInterval = pollInterval

	def connect(self):
		cancelEvent = self._cancelToken
		lastErr = None
		for family, socktype, proto, canonname, sockaddr in socket.getaddrinfo(
			self.host, self.port, 0, socket.SOCK_STREAM
		):
			if cancelEvent.is_set():
				raise UploadCancelledError()
			sock = socket.socket(family, socktype, proto)
			try:
				sock.setblocking(False)
				try:
					sock.connect(sockaddr)
				except BlockingIOError:
					pass
				waited = 0.0
				connected = False
				while waited < self._connectTimeout:
					if cancelEvent.is_set():
						sock.close()
						raise UploadCancelledError()
					_, writable, errored = select.select([], [sock], [sock], self._pollInterval)
					if errored:
						break
					if writable:
						err = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
						connected = err == 0
						break
					waited += self._pollInterval
				if not connected:
					sock.close()
					lastErr = OSError(_("Could not connect to the upload server."))
					continue
				sock.setblocking(True)
				# The TLS handshake itself is a normal blocking call, but
				# bounded to connectTimeout rather than left unbounded.
				sock.settimeout(self._connectTimeout)
				self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
				self.sock.settimeout(30)
				return
			except UploadCancelledError:
				raise
			except Exception as e:
				lastErr = e
				try:
					sock.close()
				except Exception:
					pass
				continue
		if lastErr is not None:
			raise lastErr
		raise OSError(_("Could not connect to the upload server."))


class _MultipartStream(object):
	"""Streams a multipart/form-data body from a file plus extra fields
	without loading the whole file into memory, reporting progress."""

	def __init__(self, filePath, fieldName, extraFields, progressCallback, cancelEvent):
		self._file = open(filePath, "rb")
		self._fileSize = os.path.getsize(filePath)
		self._progressCallback = progressCallback
		self._cancelEvent = cancelEvent
		boundary = uuid.uuid4().hex
		fileName = os.path.basename(filePath)
		mimeType = mimetypes.guess_type(fileName)[0] or "application/octet-stream"
		preamble = ""
		for key, value in extraFields.items():
			preamble += "--%s\r\n" % boundary
			preamble += 'Content-Disposition: form-data; name="%s"\r\n\r\n' % key
			preamble += "%s\r\n" % value
		preamble += "--%s\r\n" % boundary
		preamble += 'Content-Disposition: form-data; name="%s"; filename="%s"\r\n' % (fieldName, fileName)
		preamble += "Content-Type: %s\r\n\r\n" % mimeType
		self._preamble = preamble.encode("utf-8")
		self._epilogue = ("\r\n--%s--\r\n" % boundary).encode("utf-8")
		self.totalSize = len(self._preamble) + self._fileSize + len(self._epilogue)
		self.contentType = "multipart/form-data; boundary=%s" % boundary
		self._sent = 0
		self._stage = 0
		self._lastPercent = -1

	def read(self, size=65536):
		if self._cancelEvent.is_set():
			raise UploadCancelledError()
		data = b""
		if self._stage == 0:
			data = self._preamble
			self._stage = 1
		elif self._stage == 1:
			data = self._file.read(size)
			if not data:
				self._stage = 2
		if self._stage == 2 and not data:
			data = self._epilogue
			self._stage = 3
		if data:
			self._sent += len(data)
			if self._progressCallback and self.totalSize:
				percent = min(100, int(self._sent * 100 / self.totalSize))
				if percent != self._lastPercent:
					self._lastPercent = percent
					self._progressCallback(percent)
		return data

	def close(self):
		try:
			self._file.close()
		except Exception:
			pass


class _RawStream(object):
	"""Streams a plain file body (no multipart framing), reporting
	progress. Used for hosts that accept the file as a raw POST/PUT body,
	such as Filebin."""

	def __init__(self, filePath, progressCallback, cancelEvent):
		self._file = open(filePath, "rb")
		self.totalSize = os.path.getsize(filePath)
		self._progressCallback = progressCallback
		self._cancelEvent = cancelEvent
		self._sent = 0
		self._lastPercent = -1

	def read(self, size=65536):
		if self._cancelEvent.is_set():
			raise UploadCancelledError()
		data = self._file.read(size)
		if data:
			self._sent += len(data)
			if self._progressCallback and self.totalSize:
				percent = min(100, int(self._sent * 100 / self.totalSize))
				if percent != self._lastPercent:
					self._lastPercent = percent
					self._progressCallback(percent)
		return data

	def close(self):
		try:
			self._file.close()
		except Exception:
			pass


def _sendAllWithCancel(sock, data, cancelEvent, chunkTimeout=0.5):
	"""Sends data over sock in a way that notices a cancel request quickly,
	even if the peer stops reading and a plain sendall() would otherwise
	block for the full connection timeout. Applies a short socket timeout
	so each attempt either makes some progress or gives up quickly, and
	rechecks cancelEvent between attempts. This is safe to interrupt and
	retry, since only the count of bytes actually sent can differ - no
	data is ever skipped or resent."""
	view = memoryview(data)
	total = len(view)
	sent = 0
	originalTimeout = sock.gettimeout()
	try:
		sock.settimeout(chunkTimeout)
		while sent < total:
			if cancelEvent.is_set():
				raise UploadCancelledError()
			try:
				n = sock.send(view[sent:])
			except socket.timeout:
				continue
			except OSError:
				raise
			if not n:
				raise OSError("Connection closed by peer while sending")
			sent += n
	finally:
		try:
			sock.settimeout(originalTimeout)
		except Exception:
			pass


def _waitForResponseReady(conn, cancelEvent, pollInterval=0.5, overallTimeout=30):
	"""Polls the connection's socket for readability in short intervals,
	checking cancelEvent between each poll, so a cancel request is noticed
	within about pollInterval seconds instead of only once the full
	response timeout elapses. If the socket isn't reachable for polling
	for any reason, this just returns immediately and getresponse() falls
	back to its own normal (uninterruptible) blocking behavior."""
	sock = getattr(conn, "sock", None)
	if sock is None:
		return
	waited = 0.0
	while waited < overallTimeout:
		if cancelEvent.is_set():
			raise UploadCancelledError()
		try:
			ready = select.select([sock], [], [], pollInterval)[0]
		except Exception:
			return
		if ready:
			return
		waited += pollInterval


def _performUpload(conn, method, path, headers, stream, cancelEvent):
	"""Shared connect/request/response logic used by every host. Sends
	the body in cancellable chunks rather than one blocking call.
	Returns (status, text)."""
	cancelEvent.registerConnection(conn)
	try:
		try:
			conn.putrequest(method, path)
			for key, value in headers.items():
				conn.putheader(key, value)
			conn.endheaders()
			sock = conn.sock
			while True:
				if cancelEvent.is_set():
					raise UploadCancelledError()
				chunk = stream.read(65536)
				if not chunk:
					break
				_sendAllWithCancel(sock, chunk, cancelEvent)
		except UploadCancelledError:
			raise
		except Exception:
			if cancelEvent.is_set():
				raise UploadCancelledError()
			raise Exception(_("Could not connect to the upload server. Please check your internet connection."))
		try:
			_waitForResponseReady(conn, cancelEvent)
			resp = conn.getresponse()
			text = resp.read().decode("utf-8", errors="replace").strip()
		except UploadCancelledError:
			raise
		except Exception:
			if cancelEvent.is_set():
				raise UploadCancelledError()
			raise Exception(_("The connection was lost while uploading. Please check your internet connection and try again."))
		return resp.status, text
	finally:
		cancelEvent.clearConnection()


def _uploadToLitterbox(filePath, timeCode, progressCallback, cancelEvent):
	stream = _MultipartStream(
		filePath, "fileToUpload", {"reqtype": "fileupload", "time": timeCode}, progressCallback, cancelEvent
	)
	conn = None
	try:
		conn = _CancellableHTTPSConnection(UPLOAD_HOST, cancelEvent)
		headers = {
			"Content-Type": stream.contentType,
			"Content-Length": str(stream.totalSize),
			"User-Agent": "NVDA-CloudUploader/4.27.0",
		}
		status, text = _performUpload(conn, "POST", UPLOAD_PATH, headers, stream, cancelEvent)
		if status != 200:
			raise Exception(_("The upload server returned an error ({status}): {text}").format(status=status, text=text[:200]))
		if not text.lower().startswith("http"):
			raise Exception(_("The upload server returned an unexpected response: {text}").format(text=text[:200]))
		return text
	finally:
		stream.close()
		if conn is not None:
			try:
				conn.close()
			except Exception:
				pass


def _uploadToGofile(filePath, expiryCode, progressCallback, cancelEvent):
	stream = _MultipartStream(filePath, "file", {}, progressCallback, cancelEvent)
	conn = None
	try:
		conn = _CancellableHTTPSConnection("upload.gofile.io", cancelEvent)
		headers = {
			"Content-Type": stream.contentType,
			"Content-Length": str(stream.totalSize),
			"User-Agent": "NVDA-CloudUploader/4.27.0",
		}
		status, text = _performUpload(conn, "POST", "/uploadfile", headers, stream, cancelEvent)
		if status != 200:
			raise Exception(_("The upload server returned an error ({status}): {text}").format(status=status, text=text[:200]))
		try:
			data = json.loads(text)
		except Exception:
			raise Exception(_("The upload server returned an unexpected response: {text}").format(text=text[:200]))
		if data.get("status") != "ok":
			raise Exception(_("The upload server rejected the file: {text}").format(text=text[:200]))
		fileData = data.get("data", {}) or {}
		link = fileData.get("downloadPage") or fileData.get("downloadPageURL") or ""
		if not link.lower().startswith("http"):
			raise Exception(_("The upload server returned an unexpected response: {text}").format(text=text[:200]))
		return link
	finally:
		stream.close()
		if conn is not None:
			try:
				conn.close()
			except Exception:
				pass


def _uploadToCatbox(filePath, expiryCode, progressCallback, cancelEvent):
	stream = _MultipartStream(filePath, "fileToUpload", {"reqtype": "fileupload"}, progressCallback, cancelEvent)
	conn = None
	try:
		conn = _CancellableHTTPSConnection("catbox.moe", cancelEvent)
		headers = {
			"Content-Type": stream.contentType,
			"Content-Length": str(stream.totalSize),
			"User-Agent": "NVDA-CloudUploader/4.27.0",
		}
		status, text = _performUpload(conn, "POST", "/user/api.php", headers, stream, cancelEvent)
		if status != 200:
			raise Exception(_("The upload server returned an error ({status}): {text}").format(status=status, text=text[:200]))
		if not text.lower().startswith("http"):
			raise Exception(_("The upload server returned an unexpected response: {text}").format(text=text[:200]))
		return text
	finally:
		stream.close()
		if conn is not None:
			try:
				conn.close()
			except Exception:
				pass


def _uploadToFilebin(filePath, expiryCode, progressCallback, cancelEvent):
	fileName = os.path.basename(filePath)
	binId = uuid.uuid4().hex[:16]
	stream = _RawStream(filePath, progressCallback, cancelEvent)
	conn = None
	try:
		conn = _CancellableHTTPSConnection("filebin.net", cancelEvent)
		headers = {
			"Content-Type": "application/octet-stream",
			"Content-Length": str(stream.totalSize),
			"User-Agent": "NVDA-CloudUploader/4.27.0",
		}
		path = "/%s/%s" % (binId, urllib.parse.quote(fileName))
		status, text = _performUpload(conn, "POST", path, headers, stream, cancelEvent)
		if status not in (200, 201):
			raise Exception(_("The upload server returned an error ({status}): {text}").format(status=status, text=text[:200]))
		return "https://filebin.net/%s/%s" % (binId, urllib.parse.quote(fileName))
	finally:
		stream.close()
		if conn is not None:
			try:
				conn.close()
			except Exception:
				pass


def _uploadToUguu(filePath, expiryCode, progressCallback, cancelEvent):
	stream = _MultipartStream(filePath, "files[]", {}, progressCallback, cancelEvent)
	conn = None
	try:
		conn = _CancellableHTTPSConnection("uguu.se", cancelEvent)
		headers = {
			"Content-Type": stream.contentType,
			"Content-Length": str(stream.totalSize),
			"User-Agent": "NVDA-CloudUploader/4.27.0",
		}
		status, text = _performUpload(conn, "POST", "/upload?output=text", headers, stream, cancelEvent)
		if status != 200:
			raise Exception(_("The upload server returned an error ({status}): {text}").format(status=status, text=text[:200]))
		firstLine = text.splitlines()[0].strip() if text else ""
		if not firstLine.lower().startswith("http"):
			raise Exception(_("The upload server returned an unexpected response: {text}").format(text=text[:200]))
		return firstLine
	finally:
		stream.close()
		if conn is not None:
			try:
				conn.close()
			except Exception:
				pass


def _runSimpleUpload(hostName, method, path, stream, contentType, cancelEvent):
	"""Shared connect/send/cleanup used by the newer hosts. Returns
	(status, text)."""
	conn = None
	try:
		conn = _CancellableHTTPSConnection(hostName, cancelEvent)
		headers = {
			"Content-Type": contentType,
			"Content-Length": str(stream.totalSize),
			"User-Agent": "NVDA-CloudUploader/4.27.0",
		}
		return _performUpload(conn, method, path, headers, stream, cancelEvent)
	finally:
		stream.close()
		if conn is not None:
			try:
				conn.close()
			except Exception:
				pass


def _serverError(status, text):
	return Exception(_("The upload server returned an error ({status}): {text}").format(status=status, text=text[:200]))


def _unexpectedResponse(text):
	return Exception(_("The upload server returned an unexpected response: {text}").format(text=text[:200]))


def _firstUrlLine(text):
	firstLine = text.splitlines()[0].strip() if text else ""
	if not firstLine.lower().startswith("http"):
		raise _unexpectedResponse(text)
	return firstLine


def _uploadToBuzzheavier(filePath, expiryCode, progressCallback, cancelEvent):
	fileName = os.path.basename(filePath)
	stream = _RawStream(filePath, progressCallback, cancelEvent)
	path = "/" + urllib.parse.quote(fileName)
	status, text = _runSimpleUpload("w.buzzheavier.com", "PUT", path, stream, "application/octet-stream", cancelEvent)
	if status not in (200, 201):
		raise _serverError(status, text)
	if text.lower().startswith("http"):
		return text.splitlines()[0].strip()
	try:
		data = json.loads(text)
	except Exception:
		raise _unexpectedResponse(text)
	fileData = data.get("data") if isinstance(data, dict) else None
	fileId = fileData.get("id") if isinstance(fileData, dict) else None
	if not fileId:
		raise _unexpectedResponse(text)
	return "https://buzzheavier.com/%s" % fileId


def _uploadToX0At(filePath, expiryCode, progressCallback, cancelEvent):
	stream = _MultipartStream(filePath, "file", {"keep_name": "1"}, progressCallback, cancelEvent)
	status, text = _runSimpleUpload("x0.at", "POST", "/", stream, stream.contentType, cancelEvent)
	if status not in (200, 201):
		raise _serverError(status, text)
	return _firstUrlLine(text)


def _uploadToTempSh(filePath, expiryCode, progressCallback, cancelEvent):
	stream = _MultipartStream(filePath, "file", {}, progressCallback, cancelEvent)
	status, text = _runSimpleUpload("temp.sh", "POST", "/upload", stream, stream.contentType, cancelEvent)
	if status not in (200, 201):
		raise _serverError(status, text)
	return _firstUrlLine(text)


def _uploadToTmpfileLink(filePath, expiryCode, progressCallback, cancelEvent):
	stream = _MultipartStream(filePath, "file", {}, progressCallback, cancelEvent)
	status, text = _runSimpleUpload("tmpfile.link", "POST", "/api/upload", stream, stream.contentType, cancelEvent)
	if status not in (200, 201):
		raise _serverError(status, text)
	try:
		data = json.loads(text)
	except Exception:
		raise _unexpectedResponse(text)
	link = ""
	if isinstance(data, dict):
		# Prefer the URL-encoded link: the plain one can contain raw
		# spaces and non-ASCII characters from the original file name.
		link = data.get("downloadLinkEncoded") or data.get("downloadLink") or ""
	if not link.lower().startswith("http"):
		raise _unexpectedResponse(text)
	return link


# --- Dropbox ---
# Unlike every other host, Dropbox uploads go to the user's own account,
# so the first upload opens the browser for OAuth sign-in. The app key
# below is a public identifier, not a secret: PKCE is used instead of an
# app secret, and only a refresh token is stored, in the add-on config.
DROPBOX_APP_KEY = "2zyt8higbm50qol"
DROPBOX_REDIRECT_URI = "http://localhost:8765/"
DROPBOX_REDIRECT_PORT = 8765
DROPBOX_SINGLE_UPLOAD_LIMIT = 140 * 1024 * 1024
DROPBOX_CHUNK_SIZE = 8 * 1024 * 1024
DROPBOX_AUTH_TIMEOUT_SECONDS = 300


class _DropboxTokenError(Exception):
	"""A Dropbox OAuth token request was rejected. error holds the OAuth
	error code (e.g. invalid_grant) so callers can tell a revoked refresh
	token apart from other failures. Never contains token values."""

	def __init__(self, error, description=""):
		super().__init__(description or error)
		self.error = error
		self.description = description


class _BytesStream(object):
	"""Streams an in-memory body through _performUpload, for the small
	JSON/form requests Dropbox needs around the actual file upload."""

	def __init__(self, data):
		self._data = data
		self.totalSize = len(data)
		self._sent = 0

	def read(self, size=65536):
		chunk = self._data[self._sent:self._sent + size]
		self._sent += len(chunk)
		return chunk

	def close(self):
		pass


class _FileChunkStream(object):
	"""Streams one slice of a file (one Dropbox upload-session chunk),
	reporting progress against the whole file."""

	def __init__(self, filePath, offset, length, progressCallback, cancelEvent):
		self._file = open(filePath, "rb")
		self._file.seek(offset)
		self._remaining = length
		self.totalSize = length
		self._fileSize = os.path.getsize(filePath)
		self._sentBefore = offset
		self._sent = 0
		self._progressCallback = progressCallback
		self._cancelEvent = cancelEvent
		self._lastPercent = -1

	def read(self, size=65536):
		if self._cancelEvent.is_set():
			raise UploadCancelledError()
		if self._remaining <= 0:
			return b""
		data = self._file.read(min(size, self._remaining))
		if data:
			self._remaining -= len(data)
			self._sent += len(data)
			if self._progressCallback and self._fileSize:
				percent = min(100, int((self._sentBefore + self._sent) * 100 / self._fileSize))
				if percent != self._lastPercent:
					self._lastPercent = percent
					self._progressCallback(percent)
		return data

	def close(self):
		try:
			self._file.close()
		except Exception:
			pass


def _dropboxRequest(hostName, path, headers, stream, cancelEvent):
	"""One Dropbox API request through the shared cancellable upload
	machinery. Returns (status, text)."""
	conn = None
	try:
		conn = _CancellableHTTPSConnection(hostName, cancelEvent)
		allHeaders = {
			"Content-Length": str(stream.totalSize),
			"User-Agent": "NVDA-CloudUploader/4.27.0",
		}
		allHeaders.update(headers)
		return _performUpload(conn, "POST", path, allHeaders, stream, cancelEvent)
	finally:
		stream.close()
		if conn is not None:
			try:
				conn.close()
			except Exception:
				pass


def _dropboxParseJson(text):
	try:
		data = json.loads(text)
	except Exception:
		return None
	return data if isinstance(data, dict) else None


def _dropboxErrorTag(text):
	data = _dropboxParseJson(text)
	if data:
		error = data.get("error")
		if isinstance(error, dict):
			return error.get(".tag") or ""
	return ""


def _dropboxApiError(status, text):
	"""Turns a Dropbox API error response into a friendly exception,
	without ever including tokens or other secrets (Dropbox error bodies
	do not contain them)."""
	data = _dropboxParseJson(text)
	summary = ""
	if data:
		summary = data.get("error_summary") or ""
	tag = _dropboxErrorTag(text)
	if tag == "insufficient_space" or summary.startswith("insufficient_space"):
		return Exception(_("Your Dropbox is full, so the file could not be uploaded. Free up some space in Dropbox and try again."))
	if status == 401 or tag == "invalid_access_token":
		return Exception(_("Dropbox rejected the sign-in. Disconnect Dropbox in Cloud Uploader settings, then upload again to sign in again."))
	if summary:
		return Exception(_("Dropbox returned an error: {error}").format(error=summary))
	return _serverError(status, text)


def _dropboxTokenRequest(params, cancelEvent):
	"""POSTs to the Dropbox OAuth token endpoint. Returns the parsed
	response dict, or raises _DropboxTokenError."""
	body = urllib.parse.urlencode(params).encode("utf-8")
	status, text = _dropboxRequest(
		"api.dropboxapi.com",
		"/oauth2/token",
		{"Content-Type": "application/x-www-form-urlencoded"},
		_BytesStream(body),
		cancelEvent,
	)
	data = _dropboxParseJson(text)
	if status != 200 or not data or not data.get("access_token"):
		error = ""
		description = ""
		if data:
			error = data.get("error") or ""
			description = data.get("error_description") or ""
		raise _DropboxTokenError(error or ("http_%s" % status), description)
	return data


def _getDropboxRefreshToken():
	try:
		return config.conf["cloudUploader"]["dropboxRefreshToken"] or ""
	except Exception:
		return ""


def _storeDropboxRefreshToken(token):
	try:
		config.conf["cloudUploader"]["dropboxRefreshToken"] = token
		config.conf.save()
	except Exception as e:
		log.error("Cloud Uploader: could not save Dropbox sign-in: %s" % e)


def _dropboxStatusText():
	if _getDropboxRefreshToken():
		return _("Dropbox: connected. Uploads go to the Apps/CloudUploader NVDA folder in your Dropbox.")
	return _("Dropbox: not connected. You will be asked to sign in the first time you upload to Dropbox.")


def _dropboxBase64Url(data):
	return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _dropboxAuthorize(cancelEvent):
	"""Runs the one-time Dropbox OAuth sign-in: opens the browser and
	catches the redirect on a tiny one-shot localhost listener. Runs on
	the upload thread, never the UI thread. Returns the token response
	dict from Dropbox."""
	codeVerifier = _dropboxBase64Url(os.urandom(64))
	codeChallenge = _dropboxBase64Url(hashlib.sha256(codeVerifier.encode("ascii")).digest())
	state = _dropboxBase64Url(os.urandom(16))
	authUrl = "https://www.dropbox.com/oauth2/authorize?" + urllib.parse.urlencode({
		"client_id": DROPBOX_APP_KEY,
		"response_type": "code",
		"redirect_uri": DROPBOX_REDIRECT_URI,
		"code_challenge": codeChallenge,
		"code_challenge_method": "S256",
		"token_access_type": "offline",
		"state": state,
	})
	listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
	try:
		listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
		try:
			listener.bind(("127.0.0.1", DROPBOX_REDIRECT_PORT))
		except OSError:
			raise Exception(_("Could not start the Dropbox sign-in because local port {port} is already in use. Close whatever is using it and try again.").format(port=DROPBOX_REDIRECT_PORT))
		listener.listen(1)
		listener.settimeout(0.5)
		wx.CallAfter(
			ui.message,
			_("Dropbox sign-in opened in your browser. Sign in and allow access, then return to NVDA. The upload will continue by itself."),
		)
		webbrowser.open(authUrl)
		deadline = time.time() + DROPBOX_AUTH_TIMEOUT_SECONDS
		code = None
		while code is None:
			if cancelEvent.is_set():
				raise UploadCancelledError()
			if time.time() > deadline:
				raise Exception(_("Dropbox sign-in timed out. Nothing was uploaded. Try again when you are ready to sign in."))
			try:
				conn, _addr = listener.accept()
			except socket.timeout:
				continue
			except OSError:
				if cancelEvent.is_set():
					raise UploadCancelledError()
				continue
			try:
				conn.settimeout(5)
				request = b""
				while b"\r\n\r\n" not in request and len(request) < 16384:
					chunk = conn.recv(4096)
					if not chunk:
						break
					request += chunk
				firstLine = request.split(b"\r\n", 1)[0].decode("utf-8", errors="replace")
				parts = firstLine.split(" ")
				target = parts[1] if len(parts) >= 2 else ""
				parsed = urllib.parse.urlparse(target)
				query = urllib.parse.parse_qs(parsed.query)
				if "code" not in query and "error" not in query:
					# Favicon or similar stray request; keep waiting.
					_dropboxSendAuthPage(conn, _("Waiting for Dropbox sign-in"), _("This page is waiting for the Dropbox sign-in to finish."))
					continue
				if query.get("state", [""])[0] != state:
					_dropboxSendAuthPage(conn, _("Dropbox sign-in failed"), _("The Dropbox sign-in could not be verified. You can close this tab and try the upload again."))
					raise Exception(_("The Dropbox sign-in could not be verified. Nothing was uploaded. Please try again."))
				if "error" in query:
					_dropboxSendAuthPage(conn, _("Dropbox sign-in cancelled"), _("Dropbox access was not allowed, so nothing was uploaded. You can close this tab and return to NVDA."))
					raise Exception(_("Dropbox sign-in was cancelled or denied, so nothing was uploaded."))
				code = query["code"][0]
				_dropboxSendAuthPage(conn, _("Dropbox connected"), _("Dropbox is connected. You can close this tab and return to NVDA. Your upload is continuing."))
			finally:
				try:
					conn.close()
				except Exception:
					pass
	finally:
		try:
			listener.close()
		except Exception:
			pass
	try:
		data = _dropboxTokenRequest({
			"grant_type": "authorization_code",
			"code": code,
			"redirect_uri": DROPBOX_REDIRECT_URI,
			"client_id": DROPBOX_APP_KEY,
			"code_verifier": codeVerifier,
		}, cancelEvent)
	except _DropboxTokenError as e:
		raise Exception(_("Dropbox sign-in failed: {error}").format(error=e.description or e.error))
	refreshToken = data.get("refresh_token") or ""
	if refreshToken:
		_storeDropboxRefreshToken(refreshToken)
	wx.CallAfter(ui.message, _("Dropbox connected. Uploading your file..."))
	return data


def _dropboxSendAuthPage(conn, title, message):
	page = (
		"<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\">"
		"<title>" + title + "</title></head><body><h1>" + title + "</h1>"
		"<p>" + message + "</p></body></html>"
	).encode("utf-8")
	response = (
		b"HTTP/1.1 200 OK\r\n"
		b"Content-Type: text/html; charset=utf-8\r\n"
		b"Content-Length: " + str(len(page)).encode("ascii") + b"\r\n"
		b"Connection: close\r\n\r\n" + page
	)
	try:
		conn.sendall(response)
	except Exception:
		pass


def _dropboxGetAccessToken(cancelEvent, allowAuthorize=True):
	"""Returns a short-lived Dropbox access token, signing in first if
	needed. A revoked refresh token is cleared and sign-in runs again."""
	refreshToken = _getDropboxRefreshToken()
	if refreshToken:
		try:
			data = _dropboxTokenRequest({
				"grant_type": "refresh_token",
				"refresh_token": refreshToken,
				"client_id": DROPBOX_APP_KEY,
			}, cancelEvent)
			return data["access_token"]
		except _DropboxTokenError as e:
			if e.error != "invalid_grant":
				raise Exception(_("Dropbox sign-in failed: {error}").format(error=e.description or e.error))
			# Access was revoked in Dropbox; forget it and sign in again.
			_storeDropboxRefreshToken("")
			wx.CallAfter(ui.message, _("Your Dropbox sign-in is no longer valid, so you need to sign in again."))
	if not allowAuthorize:
		raise Exception(_("Dropbox is not connected, so Cloud Uploader cannot delete this file. Connect Dropbox by uploading to it once, or delete the file in Dropbox itself."))
	data = _dropboxAuthorize(cancelEvent)
	return data["access_token"]


def _dropboxContentUpload(accessToken, apiPath, arg, stream, cancelEvent):
	headers = {
		"Authorization": "Bearer " + accessToken,
		# ensure_ascii escapes non-ASCII file names the way Dropbox
		# requires for this header.
		"Dropbox-API-Arg": json.dumps(arg, ensure_ascii=True),
		"Content-Type": "application/octet-stream",
	}
	return _dropboxRequest("content.dropboxapi.com", apiPath, headers, stream, cancelEvent)


def _dropboxUploadSingle(accessToken, filePath, dropboxPath, progressCallback, cancelEvent):
	stream = _RawStream(filePath, progressCallback, cancelEvent)
	arg = {"path": dropboxPath, "mode": "add", "autorename": True, "mute": True}
	status, text = _dropboxContentUpload(accessToken, "/2/files/upload", arg, stream, cancelEvent)
	if status != 200:
		raise _dropboxApiError(status, text)
	return _dropboxParseJson(text) or {}


def _dropboxUploadSession(accessToken, filePath, dropboxPath, fileSize, progressCallback, cancelEvent):
	# Start the session with the first chunk.
	firstLength = min(DROPBOX_CHUNK_SIZE, fileSize)
	stream = _FileChunkStream(filePath, 0, firstLength, progressCallback, cancelEvent)
	status, text = _dropboxContentUpload(
		accessToken, "/2/files/upload_session/start", {"close": False}, stream, cancelEvent
	)
	if status != 200:
		raise _dropboxApiError(status, text)
	data = _dropboxParseJson(text) or {}
	sessionId = data.get("session_id") or ""
	if not sessionId:
		raise _unexpectedResponse(text)
	offset = firstLength
	while offset < fileSize:
		remaining = fileSize - offset
		if remaining <= DROPBOX_CHUNK_SIZE:
			break
		stream = _FileChunkStream(filePath, offset, DROPBOX_CHUNK_SIZE, progressCallback, cancelEvent)
		arg = {"cursor": {"session_id": sessionId, "offset": offset}, "close": False}
		status, text = _dropboxContentUpload(
			accessToken, "/2/files/upload_session/append_v2", arg, stream, cancelEvent
		)
		if status == 409:
			correctOffset = _dropboxCorrectOffset(text)
			if correctOffset is not None and correctOffset != offset:
				offset = correctOffset
				continue
		if status != 200:
			raise _dropboxApiError(status, text)
		offset += DROPBOX_CHUNK_SIZE
	# Finish with whatever is left (at most one chunk).
	stream = _FileChunkStream(filePath, offset, fileSize - offset, progressCallback, cancelEvent)
	arg = {
		"cursor": {"session_id": sessionId, "offset": offset},
		"commit": {"path": dropboxPath, "mode": "add", "autorename": True, "mute": True},
	}
	status, text = _dropboxContentUpload(
		accessToken, "/2/files/upload_session/finish", arg, stream, cancelEvent
	)
	if status != 200:
		raise _dropboxApiError(status, text)
	return _dropboxParseJson(text) or {}


def _dropboxCorrectOffset(text):
	data = _dropboxParseJson(text)
	if data:
		error = data.get("error")
		if isinstance(error, dict):
			correct = error.get("correct_offset")
			if isinstance(correct, int):
				return correct
	return None


def _dropboxSharedLink(accessToken, pathDisplay, cancelEvent):
	headers = {
		"Authorization": "Bearer " + accessToken,
		"Content-Type": "application/json",
	}
	body = json.dumps({
		"path": pathDisplay,
		"settings": {"requested_visibility": "public"},
	}).encode("utf-8")
	status, text = _dropboxRequest(
		"api.dropboxapi.com",
		"/2/sharing/create_shared_link_with_settings",
		headers,
		_BytesStream(body),
		cancelEvent,
	)
	if status == 200:
		data = _dropboxParseJson(text) or {}
		if data.get("url"):
			return data["url"]
		raise _unexpectedResponse(text)
	if _dropboxErrorTag(text) == "shared_link_already_exists":
		data = _dropboxParseJson(text) or {}
		error = data.get("error") or {}
		existing = error.get("shared_link_already_exists") or {}
		metadata = existing.get("metadata") or {}
		if metadata.get("url"):
			return metadata["url"]
		# Fall back to listing the existing links for this file.
		body = json.dumps({"path": pathDisplay, "direct_only": True}).encode("utf-8")
		status, text = _dropboxRequest(
			"api.dropboxapi.com",
			"/2/sharing/list_shared_links",
			headers,
			_BytesStream(body),
			cancelEvent,
		)
		if status == 200:
			data = _dropboxParseJson(text) or {}
			links = data.get("links") or []
			if links and links[0].get("url"):
				return links[0]["url"]
		raise _dropboxApiError(status, text)
	raise _dropboxApiError(status, text)


def _dropboxDirectDownloadLink(url):
	# Other direct-download hosts hand out links that download the file
	# straight away, so do the same here: dl=1 instead of the preview
	# page dl=0 opens.
	if "dl=0" in url:
		return url.replace("dl=0", "dl=1", 1)
	if "dl=1" in url:
		return url
	separator = "&" if "?" in url else "?"
	return url + separator + "dl=1"


def _uploadToDropbox(filePath, expiryCode, progressCallback, cancelEvent):
	accessToken = _dropboxGetAccessToken(cancelEvent)
	fileName = os.path.basename(filePath)
	# App-folder access: this path is inside Apps/CloudUploader NVDA.
	dropboxPath = "/" + fileName
	fileSize = os.path.getsize(filePath)
	if fileSize <= DROPBOX_SINGLE_UPLOAD_LIMIT:
		metadata = _dropboxUploadSingle(accessToken, filePath, dropboxPath, progressCallback, cancelEvent)
	else:
		metadata = _dropboxUploadSession(accessToken, filePath, dropboxPath, fileSize, progressCallback, cancelEvent)
	pathDisplay = metadata.get("path_display") or dropboxPath
	link = _dropboxSharedLink(accessToken, pathDisplay, cancelEvent)
	# The path (and id) are kept in history so the file can later be
	# deleted from Dropbox from inside the add-on.
	return _dropboxDirectDownloadLink(link), pathDisplay, metadata.get("id") or ""


def _deleteFromDropbox(dropboxPath, cancelEvent):
	"""Deletes one file from the app folder. The shared link dies with
	the file. Raises a friendly exception on failure; a file that is
	already gone counts as deleted."""
	accessToken = _dropboxGetAccessToken(cancelEvent, allowAuthorize=False)
	headers = {
		"Authorization": "Bearer " + accessToken,
		"Content-Type": "application/json",
	}
	body = json.dumps({"path": dropboxPath}).encode("utf-8")
	status, text = _dropboxRequest(
		"api.dropboxapi.com", "/2/files/delete_v2", headers, _BytesStream(body), cancelEvent
	)
	if status == 200:
		return
	if status == 409 and "not_found" in text:
		return
	raise _dropboxApiError(status, text)


def _isDropboxEntry(entry):
	if entry.get("host") == "dropbox":
		return True
	# Entries from before the host was recorded: go by the link.
	return "dropbox.com" in (entry.get("link") or "")


class _ChoiceDialog(wx.Dialog):
	"""A question with named choices. Cancel is focused by default and
	Escape cancels, so nothing destructive happens by accident."""

	def __init__(self, parent, title, message, choices):
		super().__init__(parent, title=title)
		self.choice = None
		mainSizer = wx.BoxSizer(wx.VERTICAL)
		mainSizer.Add(wx.StaticText(self, label=message), flag=wx.ALL, border=10)
		cancelBtn = None
		for label, value in choices:
			btn = wx.Button(self, label=label)
			btn.Bind(wx.EVT_BUTTON, lambda evt, v=value: self._onChoice(v))
			mainSizer.Add(btn, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, border=10)
			if value is None:
				cancelBtn = btn
		self.SetSizerAndFit(mainSizer)
		self.SetEscapeId(wx.ID_CANCEL)
		self.Bind(wx.EVT_CHAR_HOOK, self._onCharHook)
		if cancelBtn is not None:
			cancelBtn.SetDefault()
			cancelBtn.SetFocus()

	def _onChoice(self, value):
		self.choice = value
		self.EndModal(wx.ID_OK if value is not None else wx.ID_CANCEL)

	def _onCharHook(self, evt):
		if evt.GetKeyCode() == wx.WXK_ESCAPE:
			self.choice = None
			self.EndModal(wx.ID_CANCEL)
			return
		evt.Skip()


def _showChoiceDialog(parent, title, message, choices):
	"""Shows _ChoiceDialog modally; returns the chosen value, or None
	for Cancel / Escape."""
	gui.mainFrame.prePopup()
	try:
		dlg = _ChoiceDialog(parent, title, message, choices)
		try:
			dlg.ShowModal()
			return dlg.choice
		finally:
			wx.CallAfter(dlg.Destroy)
	finally:
		gui.mainFrame.postPopup()


def _askRemoveLink(parent, entry, onRemove, onDeletedFromDropbox):
	"""Confirmation flow for removing a history link. Normal hosts get a
	simple confirmation. Dropbox entries first ask whether to delete
	the file from Dropbox or only remove the link. Returns True when
	the caller dialog may close, False to keep it open."""
	if _isDropboxEntry(entry):
		choice = _showChoiceDialog(
			parent,
			_("Remove link from history"),
			_("What do you want to do with this Dropbox file?"),
			[
				(_("Delete file from Dropbox"), "deleteFile"),
				(_("Remove link from history only"), "removeOnly"),
				(_("Cancel"), None),
			],
		)
		if choice == "deleteFile":
			return _confirmAndDeleteFromDropbox(parent, entry, onDeletedFromDropbox)
		if choice == "removeOnly":
			onRemove()
			return True
		return False
	choice = _showChoiceDialog(
		parent,
		_("Remove link from history"),
		_("Remove this link from your history? The file stays on the server until it expires."),
		[
			(_("Remove link"), "remove"),
			(_("Cancel"), None),
		],
	)
	if choice == "remove":
		onRemove()
		return True
	return False


def _confirmAndDeleteFromDropbox(parent, entry, onDeleted):
	"""Confirm, then delete a Dropbox history entry's file on a thread.
	Returns True when the caller dialog may close (deletion started or
	nothing more to do here), False to keep it open."""
	fileName = entry.get("fileName", "")
	dropboxPath = entry.get("dropboxPath") or ""
	if not dropboxPath:
		gui.messageBox(
			_("Cloud Uploader does not know where this file is in your Dropbox, because it was uploaded before deleting from the add-on existed. Delete it in Dropbox itself, in the Apps/CloudUploader NVDA folder."),
			_("Delete from Dropbox"),
			wx.OK | wx.ICON_INFORMATION,
			parent,
		)
		return False
	choice = _showChoiceDialog(
		parent,
		_("Delete from Dropbox"),
		_("Delete {fileName} from your Dropbox? The link will stop working. This cannot be undone from Cloud Uploader.").format(fileName=fileName),
		[
			(_("Delete"), "delete"),
			(_("Cancel"), None),
		],
	)
	if choice != "delete":
		return False
	ui.message(_("Deleting {fileName} from Dropbox...").format(fileName=fileName))
	cancelEvent = _CancelToken()
	def worker():
		try:
			_deleteFromDropbox(dropboxPath, cancelEvent)
		except Exception as e:
			log.error("Cloud Uploader: could not delete from Dropbox: %s" % e)
			wx.CallAfter(_deleteFromDropboxFailed, parent, str(e))
			return
		wx.CallAfter(onDeleted, entry)
	threading.Thread(target=worker, daemon=True).start()
	return True


def _deleteFromDropboxFailed(parent, message):
	gui.messageBox(
		_("Could not delete the file from Dropbox: {error}").format(error=message),
		_("Delete from Dropbox"),
		wx.OK | wx.ICON_ERROR,
		parent,
	)


def _checkHostReachable(hostName, path="/", timeout=3):
	"""Returns True if hostName responds to an HTTP request at all, even
	with an error status - we're only checking whether the server is up,
	not whether the specific endpoint would accept an upload."""
	conn = None
	try:
		conn = http.client.HTTPSConnection(hostName, timeout=timeout)
		conn.request("HEAD", path, headers={"User-Agent": "NVDA-CloudUploader/4.27.0"})
		resp = conn.getresponse()
		resp.read()
		return True
	except Exception:
		return False
	finally:
		if conn is not None:
			try:
				conn.close()
			except Exception:
				pass


def _checkAllHosts(hosts, timeout=3):
	"""Checks every host's reachability in parallel rather than one at a
	time, so the total wait stays close to a single timeout instead of
	growing with the number of hosts."""
	results = [None] * len(hosts)

	def worker(i, host):
		results[i] = (host, host.checkStatus(timeout=timeout))

	threads = []
	for i, host in enumerate(hosts):
		t = threading.Thread(target=worker, args=(i, host), daemon=True)
		threads.append(t)
		t.start()
	for t in threads:
		t.join(timeout=timeout + 2)
	for i, host in enumerate(hosts):
		if results[i] is None:
			results[i] = (hosts[i], False)
	return results


class UploadHost(object):
	"""Base class describing an anonymous file host cloud Uploader can send
	files to."""

	key = ""
	label = ""
	expiryOptions = []
	checkHost = ""
	checkPath = "/"

	def upload(self, filePath, expiryCode, progressCallback, cancelEvent):
		raise NotImplementedError

	def checkStatus(self, timeout=3):
		return _checkHostReachable(self.checkHost, self.checkPath, timeout=timeout)


class LitterboxHost(UploadHost):
	key = "litterbox"
	label = _("Litterbox (catbox.moe) - kept 1 hour to 3 days depending on your choice, but renames your file")
	expiryOptions = EXPIRY_OPTIONS
	checkHost = "litterbox.catbox.moe"

	def upload(self, filePath, expiryCode, progressCallback, cancelEvent):
		return _uploadToLitterbox(filePath, expiryCode, progressCallback, cancelEvent)


class GofileHost(UploadHost):
	key = "gofile"
	label = _("Gofile - keeps your original file name on a download page, kept about 10 days")
	expiryOptions = GOFILE_EXPIRY_OPTIONS
	checkHost = "upload.gofile.io"

	def upload(self, filePath, expiryCode, progressCallback, cancelEvent):
		return _uploadToGofile(filePath, expiryCode, progressCallback, cancelEvent)


class CatboxHost(UploadHost):
	key = "catbox"
	label = _("Catbox (catbox.moe) - permanent storage, but renames your file")
	expiryOptions = CATBOX_EXPIRY_OPTIONS
	checkHost = "catbox.moe"

	def upload(self, filePath, expiryCode, progressCallback, cancelEvent):
		return _uploadToCatbox(filePath, expiryCode, progressCallback, cancelEvent)


class FilebinHost(UploadHost):
	key = "filebin"
	label = _("Filebin - keeps your original file name, but not a direct download link, expires in about 6 days")
	expiryOptions = FILEBIN_EXPIRY_OPTIONS
	checkHost = "filebin.net"

	def upload(self, filePath, expiryCode, progressCallback, cancelEvent):
		return _uploadToFilebin(filePath, expiryCode, progressCallback, cancelEvent)


class UguuHost(UploadHost):
	key = "uguu"
	label = _("Uguu - temporary storage, about 48 hours, renames your file")
	expiryOptions = UGUU_EXPIRY_OPTIONS
	checkHost = "uguu.se"

	def upload(self, filePath, expiryCode, progressCallback, cancelEvent):
		return _uploadToUguu(filePath, expiryCode, progressCallback, cancelEvent)


class BuzzheavierHost(UploadHost):
	key = "buzzheavier"
	label = _("Buzzheavier - download page (not a direct link), keeps your original file name, kept 15 days and extended by downloads")
	expiryOptions = BUZZHEAVIER_EXPIRY_OPTIONS
	checkHost = "buzzheavier.com"

	def upload(self, filePath, expiryCode, progressCallback, cancelEvent):
		return _uploadToBuzzheavier(filePath, expiryCode, progressCallback, cancelEvent)


class X0AtHost(UploadHost):
	key = "x0at"
	label = _("x0.at - direct download link, keeps your file name, kept 3 to 100 days depending on file size")
	expiryOptions = X0AT_EXPIRY_OPTIONS
	checkHost = "x0.at"

	def upload(self, filePath, expiryCode, progressCallback, cancelEvent):
		return _uploadToX0At(filePath, expiryCode, progressCallback, cancelEvent)


class TempShHost(UploadHost):
	key = "tempsh"
	label = _("temp.sh - download page (not a direct link), keeps your file name, kept 3 days")
	expiryOptions = TEMPSH_EXPIRY_OPTIONS
	checkHost = "temp.sh"

	def upload(self, filePath, expiryCode, progressCallback, cancelEvent):
		return _uploadToTempSh(filePath, expiryCode, progressCallback, cancelEvent)


class TmpfileLinkHost(UploadHost):
	key = "tmpfilelink"
	label = _("tmpfile.link - direct download link, keeps your file name, kept 7 days, files up to 100 MB")
	expiryOptions = TMPFILELINK_EXPIRY_OPTIONS
	checkHost = "tmpfile.link"

	def upload(self, filePath, expiryCode, progressCallback, cancelEvent):
		return _uploadToTmpfileLink(filePath, expiryCode, progressCallback, cancelEvent)



class DropboxHost(UploadHost):
	key = "dropbox"
	label = _("Dropbox - uploads to your own Dropbox account, permanent direct download link, keeps your file name")
	expiryOptions = DROPBOX_EXPIRY_OPTIONS
	checkHost = "api.dropboxapi.com"

	lastDropboxPath = ""
	lastDropboxId = ""

	def upload(self, filePath, expiryCode, progressCallback, cancelEvent):
		link, self.lastDropboxPath, self.lastDropboxId = _uploadToDropbox(
			filePath, expiryCode, progressCallback, cancelEvent
		)
		return link


ALL_HOSTS = [
	LitterboxHost(), GofileHost(), CatboxHost(), FilebinHost(), UguuHost(),
	BuzzheavierHost(), X0AtHost(), TempShHost(), TmpfileLinkHost(), DropboxHost(),
]
HOSTS_BY_KEY = {host.key: host for host in ALL_HOSTS}


class HostChoiceDialog(wx.Dialog):
	"""Lets the user pick an upload host, with a button to check which
	hosts are currently reachable before deciding."""

	def __init__(self, parent, hosts, autoCheck=False):
		super().__init__(parent, title=_("Upload host"), style=wx.CAPTION)
		self.hosts = hosts
		self._checking = False
		self._displayIndices = list(range(len(hosts)))

		mainSizer = wx.BoxSizer(wx.VERTICAL)
		label = wx.StaticText(self, label=_("Which host should this file be uploaded to?"))
		mainSizer.Add(label, flag=wx.ALL, border=10)

		self.listBox = wx.ListBox(self, choices=[host.label for host in hosts], style=wx.LB_SINGLE)
		self.listBox.SetSelection(0)
		mainSizer.Add(self.listBox, flag=wx.LEFT | wx.RIGHT | wx.EXPAND, border=10, proportion=1)

		self.checkBtn = wx.Button(self, label=_("&Check which hosts are up"))
		self.checkBtn.Bind(wx.EVT_BUTTON, self.onCheckStatus)
		mainSizer.Add(self.checkBtn, flag=wx.ALL | wx.ALIGN_CENTER, border=10)

		btnSizer = wx.StdDialogButtonSizer()
		okBtn = wx.Button(self, id=wx.ID_OK, label=_("&OK"))
		okBtn.SetDefault()
		cancelBtn = wx.Button(self, id=wx.ID_CANCEL, label=_("Cancel"))
		cancelBtn.Bind(wx.EVT_BUTTON, self.onCancel)
		btnSizer.AddButton(okBtn)
		btnSizer.AddButton(cancelBtn)
		btnSizer.Realize()
		mainSizer.Add(btnSizer, flag=wx.ALL | wx.ALIGN_CENTER, border=10)

		self.SetSizerAndFit(mainSizer)
		self.SetSize((400, self.GetSize().GetHeight()))
		self.SetEscapeId(wx.ID_CANCEL)
		self.Bind(wx.EVT_CHAR_HOOK, self._onCharHook)
		self.Bind(wx.EVT_CLOSE, self.onCancel)

		if autoCheck:
			wx.CallAfter(self.onCheckStatus, None)

	def _onCharHook(self, evt):
		if evt.GetKeyCode() == wx.WXK_ESCAPE:
			self.EndModal(wx.ID_CANCEL)
			return
		evt.Skip()

	def onCancel(self, evt):
		self.EndModal(wx.ID_CANCEL)
		if hasattr(evt, "Veto"):
			evt.Veto()

	def GetSelection(self):
		sel = self.listBox.GetSelection()
		if sel < 0 or sel >= len(self._displayIndices):
			return -1
		return self._displayIndices[sel]

	def onCheckStatus(self, evt):
		if self._checking:
			return
		self._checking = True
		ui.message(_("Checking which hosts are up, please wait..."))
		threading.Thread(target=self._checkThread, daemon=True).start()

	def _checkThread(self):
		results = _checkAllHosts(self.hosts, timeout=3)
		wx.CallAfter(self._applyResults, results)

	def _applyResults(self, results):
		self._checking = False
		onlyWorking = False
		try:
			onlyWorking = config.conf["cloudUploader"]["showOnlyWorkingHosts"]
		except Exception:
			pass
		upCount = sum(1 for host, ok in results if ok)

		def buildLabels(filterToWorking):
			labels = []
			indices = []
			for i, (host, ok) in enumerate(results):
				if filterToWorking and not ok:
					continue
				if ok:
					labels.append(_("{label} - working").format(label=host.label))
				else:
					labels.append(_("{label} - not responding").format(label=host.label))
				indices.append(i)
			return labels, indices

		labels, indices = buildLabels(onlyWorking)
		if not labels:
			# Filtering left nothing (e.g. every host failed) - fall back to
			# showing everything so the dialog isn't left empty.
			labels, indices = buildLabels(False)
		try:
			self.listBox.Set(labels)
			self._displayIndices = indices
			if labels:
				self.listBox.SetSelection(0)
		except RuntimeError:
			return
		# Deferred to its own event-loop turn so it reliably lands after the
		# list content change instead of leaving focus on the check button.
		wx.CallAfter(self._focusListBox)
		ui.message(
			_("Server check complete. {up} of {total} hosts are working.").format(up=upCount, total=len(results))
		)

	def _focusListBox(self):
		try:
			self.listBox.SetFocus()
		except RuntimeError:
			pass


_ID_CHOOSE_ANOTHER_HOST = wx.ID_HIGHEST + 1


class UploadErrorDialog(wx.Dialog):
	"""Shown when an upload fails, offering to retry the same host, switch
	to a different host, or give up."""

	def __init__(self, parent, message, fileName=None):
		super().__init__(parent, title=_("Upload failed"), style=wx.CAPTION)

		mainSizer = wx.BoxSizer(wx.VERTICAL)
		if fileName:
			# Name the file first, so it is clear which upload this
			# dialog is about before the user decides to retry it.
			fileText = wx.StaticText(
				self, label=_("Upload of {fileName} failed").format(fileName=fileName)
			)
			fileText.Wrap(380)
			mainSizer.Add(fileText, flag=wx.TOP | wx.LEFT | wx.RIGHT, border=10)
		text = wx.StaticText(self, label=message)
		text.Wrap(380)
		mainSizer.Add(text, flag=wx.ALL, border=10)

		retryBtn = wx.Button(self, label=_("&Retry the same host"))
		retryBtn.Bind(wx.EVT_BUTTON, self.onRetry)
		mainSizer.Add(retryBtn, flag=wx.ALL | wx.EXPAND, border=5)

		chooseBtn = wx.Button(self, label=_("&Choose another host"))
		chooseBtn.Bind(wx.EVT_BUTTON, self.onChooseAnother)
		mainSizer.Add(chooseBtn, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, border=5)

		cancelBtn = wx.Button(self, id=wx.ID_CANCEL, label=_("&Cancel upload"))
		cancelBtn.Bind(wx.EVT_BUTTON, self.onCancel)
		mainSizer.Add(cancelBtn, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, border=5)

		self.SetSizerAndFit(mainSizer)
		self.SetSize((380, self.GetSize().GetHeight()))
		self.SetEscapeId(wx.ID_CANCEL)
		self.Bind(wx.EVT_CHAR_HOOK, self._onCharHook)
		self.Bind(wx.EVT_CLOSE, self.onCancel)
		retryBtn.SetFocus()

	def _onCharHook(self, evt):
		if evt.GetKeyCode() == wx.WXK_ESCAPE:
			self.EndModal(wx.ID_CANCEL)
			return
		evt.Skip()

	def onRetry(self, evt):
		self.EndModal(wx.ID_RETRY)

	def onChooseAnother(self, evt):
		self.EndModal(_ID_CHOOSE_ANOTHER_HOST)

	def onCancel(self, evt):
		self.EndModal(wx.ID_CANCEL)
		if hasattr(evt, "Veto"):
			evt.Veto()


class LinkDialog(wx.Dialog):
	"""Copy / open / (optionally delete) a single link. Used both right after
	an upload and when activating an item in the history list."""

	def __init__(self, parent, title, message, link, showDelete=False, onDelete=None, showDeleteFromServer=False, onDeleteFromServer=None):
		super().__init__(parent, title=title)
		self.link = link
		self.onDelete = onDelete
		self.onDeleteFromServer = onDeleteFromServer

		mainSizer = wx.BoxSizer(wx.VERTICAL)
		mainSizer.Add(wx.StaticText(self, label=message), flag=wx.ALL, border=10)
		self.linkCtrl = wx.TextCtrl(self, value=link, style=wx.TE_READONLY, size=(420, -1))
		mainSizer.Add(self.linkCtrl, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, border=10)

		btnSizer = wx.BoxSizer(wx.HORIZONTAL)
		copyBtn = wx.Button(self, label=_("&Copy link"))
		copyBtn.Bind(wx.EVT_BUTTON, self.onCopy)
		btnSizer.Add(copyBtn, flag=wx.ALL, border=5)
		openBtn = wx.Button(self, label=_("&Open in browser"))
		openBtn.Bind(wx.EVT_BUTTON, self.onOpen)
		btnSizer.Add(openBtn, flag=wx.ALL, border=5)
		if showDeleteFromServer:
			deleteServerBtn = wx.Button(self, label=_("Delete from &Dropbox"))
			deleteServerBtn.Bind(wx.EVT_BUTTON, self.onDeleteFromServerClicked)
			btnSizer.Add(deleteServerBtn, flag=wx.ALL, border=5)
		if showDelete:
			deleteBtn = wx.Button(self, label=_("&Remove link from history"))
			deleteBtn.Bind(wx.EVT_BUTTON, self.onDeleteClicked)
			btnSizer.Add(deleteBtn, flag=wx.ALL, border=5)
		closeBtn = wx.Button(self, label=_("Clos&e"))
		closeBtn.Bind(wx.EVT_BUTTON, self.onClose)
		btnSizer.Add(closeBtn, flag=wx.ALL, border=5)
		mainSizer.Add(btnSizer, flag=wx.ALIGN_CENTER)

		self.SetSizerAndFit(mainSizer)
		self.SetEscapeId(wx.ID_CANCEL)
		self.Bind(wx.EVT_CHAR_HOOK, self._onCharHook)
		copyBtn.SetDefault()
		self.Bind(wx.EVT_SHOW, self._onShow)

	def _onCharHook(self, evt):
		if evt.GetKeyCode() == wx.WXK_ESCAPE:
			self.EndModal(wx.ID_CANCEL)
			return
		evt.Skip()

	def _onShow(self, evt):
		if evt.IsShown():
			self.linkCtrl.SetFocus()
			self.linkCtrl.SelectAll()
		evt.Skip()

	def onCopy(self, evt):
		api.copyToClip(self.link, notify=True)

	def onOpen(self, evt):
		webbrowser.open(self.link)
		ui.message(_("Opening link in your browser"))

	def onClose(self, evt):
		self.EndModal(wx.ID_CANCEL)

	def onDeleteFromServerClicked(self, evt):
		# The callback returns False to keep this dialog open (for
		# example when the user says no at the confirmation).
		if self.onDeleteFromServer and self.onDeleteFromServer() is False:
			return
		self.EndModal(wx.ID_CANCEL)

	def onDeleteClicked(self, evt):
		# The callback returns False to keep this dialog open (for
		# example when the user cancels the confirmation).
		if self.onDelete and self.onDelete() is False:
			return
		self.EndModal(wx.ID_CANCEL)


class LinkHistoryDialog(wx.Dialog):
	def __init__(self, parent, history, onChange):
		super().__init__(parent, title=_("Upload history"), size=(520, 350))
		self.history = history
		self.onChange = onChange

		mainSizer = wx.BoxSizer(wx.VERTICAL)
		hint = _("Enter for options, control+C to copy, delete key to remove a link, with confirmation. For Dropbox links it asks whether to delete the file from Dropbox or only remove the link from history. Most recent first.") if history else _("You haven't uploaded any files yet.")
		mainSizer.Add(wx.StaticText(self, label=hint), flag=wx.ALL, border=10)

		self.listCtrl = wx.ListCtrl(self, style=wx.LC_REPORT | wx.LC_SINGLE_SEL)
		self.listCtrl.InsertColumn(0, _("File"), width=220)
		self.listCtrl.InsertColumn(1, _("Expires"), width=140)
		self.listCtrl.InsertColumn(2, _("Uploaded"), width=140)
		self._populateList()
		mainSizer.Add(self.listCtrl, proportion=1, flag=wx.LEFT | wx.RIGHT | wx.EXPAND, border=10)
		self.listCtrl.Bind(wx.EVT_LIST_ITEM_ACTIVATED, self.onActivate)
		self.listCtrl.Bind(wx.EVT_KEY_DOWN, self.onKeyDown)

		closeBtn = wx.Button(self, label=_("Clos&e"))
		closeBtn.Bind(wx.EVT_BUTTON, self.onClose)
		mainSizer.Add(closeBtn, flag=wx.ALIGN_CENTER | wx.ALL, border=5)

		self.SetSizerAndFit(mainSizer)
		self.SetEscapeId(wx.ID_CANCEL)
		self.Bind(wx.EVT_CHAR_HOOK, self._onCharHook)
		if history:
			self.listCtrl.SetFocus()
			self.listCtrl.Select(0)
			self.listCtrl.Focus(0)

	def _onCharHook(self, evt):
		if evt.GetKeyCode() == wx.WXK_ESCAPE:
			self.EndModal(wx.ID_CANCEL)
			return
		evt.Skip()

	def onClose(self, evt):
		self.EndModal(wx.ID_CANCEL)

	def _populateList(self):
		self.listCtrl.DeleteAllItems()
		now = datetime.datetime.now()
		for entry in self.history:
			index = self.listCtrl.InsertItem(self.listCtrl.GetItemCount(), entry.get("fileName", ""))
			self.listCtrl.SetItem(index, 1, _formatUntil(entry.get("expiresAt", ""), now))
			self.listCtrl.SetItem(index, 2, _formatSince(entry.get("uploadedAt", ""), now))

	def _getSelectedIndex(self):
		index = self.listCtrl.GetFirstSelected()
		if index == -1:
			ui.message(_("Please select an item first"))
		return index

	def _removeAt(self, index):
		fileName = self.history[index].get("fileName", "")
		del self.history[index]
		self._populateList()
		self.onChange(self.history)
		ui.message(_("Removed {fileName}").format(fileName=fileName))

	def onActivate(self, evt):
		index = evt.GetIndex()
		if not (0 <= index < len(self.history)):
			return
		entry = self.history[index]
		now = datetime.datetime.now()
		gui.mainFrame.prePopup()
		try:
			dlg = LinkDialog(
				self,
				_("Link options"),
				_("{fileName} - {since}, expires {until}").format(
					fileName=entry.get("fileName", ""),
					since=_formatSince(entry.get("uploadedAt", ""), now),
					until=_formatUntil(entry.get("expiresAt", ""), now),
				),
				entry["link"],
				showDelete=True,
				onDelete=lambda: _askRemoveLink(
					self, entry, lambda: self._removeAt(index), self._onDeletedFromServer
				),
				showDeleteFromServer=_isDropboxEntry(entry),
				onDeleteFromServer=lambda: _confirmAndDeleteFromDropbox(
					self, entry, self._onDeletedFromServer
				),
			)
			dlg.ShowModal()
			wx.CallAfter(dlg.Destroy)
		finally:
			gui.mainFrame.postPopup()

	def _onDeletedFromServer(self, entry):
		fileName = entry.get("fileName", "")
		if entry in self.history:
			self.history.remove(entry)
			self._populateList()
			self.onChange(self.history)
		ui.message(_("Deleted {fileName} from Dropbox").format(fileName=fileName))

	def onKeyDown(self, evt):
		keyCode = evt.GetKeyCode()
		if keyCode == wx.WXK_DELETE:
			index = self._getSelectedIndex()
			if index != -1:
				entry = self.history[index]
				_askRemoveLink(
					self, entry, lambda: self._removeAt(index), self._onDeletedFromServer
				)
		elif evt.ControlDown() and keyCode == ord("C"):
			index = self._getSelectedIndex()
			if index != -1:
				api.copyToClip(self.history[index]["link"], notify=True)
		else:
			evt.Skip()


class UploadProgressDialog(wx.Dialog):
	"""A minimal progress dialog for uploads.

	Unlike wx.ProgressDialog, updateProgress never pumps the event queue
	internally. wx.ProgressDialog.Update() does that on every call, which
	let code scheduled for when the upload finished run reentrantly while
	an Update() for this same dialog hadn't returned - two paths tearing
	down the same native window at once, crashing NVDA. A plain wx.Gauge
	has no such behavior."""

	def __init__(self, parent, title, message):
		super().__init__(parent, title=title, style=wx.CAPTION)
		self._startTime = time.time()
		self._onCancel = None

		mainSizer = wx.BoxSizer(wx.VERTICAL)
		self.messageCtrl = wx.StaticText(self, label=message)
		mainSizer.Add(self.messageCtrl, flag=wx.ALL | wx.EXPAND, border=10)
		self.gauge = wx.Gauge(self, range=100, size=(300, -1))
		mainSizer.Add(self.gauge, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, border=10)
		self.elapsedCtrl = wx.StaticText(self, label=_("Elapsed time: 0:00"))
		mainSizer.Add(self.elapsedCtrl, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM, border=10)
		cancelBtn = wx.Button(self, id=wx.ID_CANCEL, label=_("Cancel"))
		cancelBtn.Bind(wx.EVT_BUTTON, self._onCancelClicked)
		mainSizer.Add(cancelBtn, flag=wx.ALIGN_CENTER | wx.BOTTOM, border=10)

		self.SetSizerAndFit(mainSizer)
		self.CenterOnParent()
		self.Bind(wx.EVT_CLOSE, self._onCancelClicked)

		self._timer = wx.Timer(self)
		self.Bind(wx.EVT_TIMER, self._onTimer, self._timer)
		self._timer.Start(1000)

	def setOnCancel(self, callback):
		self._onCancel = callback

	def _onCancelClicked(self, evt):
		if self._onCancel:
			self._onCancel()
		if hasattr(evt, "Veto"):
			evt.Veto()

	def _onTimer(self, evt):
		elapsed = int(time.time() - self._startTime)
		minutes, seconds = divmod(elapsed, 60)
		self.elapsedCtrl.SetLabel(_("Elapsed time: {m}:{s:02d}").format(m=minutes, s=seconds))

	def updateProgress(self, percent, message):
		self.gauge.SetValue(percent)
		self.messageCtrl.SetLabel(message)

	def stopTimer(self):
		if self._timer.IsRunning():
			self._timer.Stop()



class _StreamingPreviewPlayer(object):
	"""Plays mixed PCM from memory through waveOut, applying per-track
	gains on the fly as each buffer is filled. Changing gains takes effect
	on the next buffer (~50ms) with no file rewrite - like a media player."""

	NUM_BUFFERS = 4
	BUFFER_MS = 50
	WHDR_DONE = 0x00000001

	def __init__(self):
		self._handle = None
		self._headers = []
		self._buffers = []
		self._micBase = None
		self._sysBase = None
		self._single = None
		self._micGain = 0.0
		self._sysGain = 0.0
		self._pos = 0  # byte offset into stereo stream
		self._rate = 44100
		self._frameBytes = 4
		self._playing = False
		self._length = 0
		# WASAPI fallback (see start()): used when the legacy winmm waveOut
		# API won't open any device at all (observed on some Windows 7
		# systems, where it returns no usable MMRESULT for any device ID).
		self._usingWasapi = False
		self._wasapiEnumerator = None
		self._wasapiDevice = None
		self._wasapiClient = None
		self._wasapiRenderClient = None
		self._wasapiBufferFrames = 0

	@property
	def isPlaying(self):
		return self._playing

	@property
	def positionMs(self):
		if self._rate <= 0:
			return 0
		return int((self._pos // self._frameBytes) * 1000.0 / self._rate)

	@property
	def lengthMs(self):
		if self._rate <= 0:
			return 0
		return int((self._length // self._frameBytes) * 1000.0 / self._rate)

	def setGains(self, micGainDb, sysGainDb):
		self._micGain = float(micGainDb)
		self._sysGain = float(sysGainDb)

	def start(self, micBase, sysBase, singleData, sampleRate, micGainDb=0.0, sysGainDb=0.0, startMs=0, singleChannels=2):
		self.stop()
		self._micBase = micBase
		self._sysBase = sysBase
		self._micGain = float(micGainDb)
		self._sysGain = float(sysGainDb)
		self._rate = int(sampleRate or 44100)
		self._frameBytes = 4
		# Always feed waveOut stereo PCM. Mono single-source recordings must
		# be upmixed here; playing mono bytes as stereo frames doubles the
		# perceived sample rate (classic chipmunk effect).
		if micBase is not None and sysBase is not None:
			self._single = None
			self._length = min(len(micBase), len(sysBase))
			self._length -= self._length % self._frameBytes
		elif singleData is not None:
			channels = int(singleChannels) if singleChannels else 2
			if channels == 1:
				self._single = _toStereo16(singleData, 1)
			else:
				self._single = bytearray(singleData)
			self._length = len(self._single)
			self._length -= self._length % self._frameBytes
		else:
			self._single = None
			self._length = 0
		self._pos = int(startMs * self._rate / 1000.0) * self._frameBytes
		self._pos = max(0, min(self._pos, max(0, self._length - self._frameBytes)))

		fmt = WAVEFORMATEX()
		fmt.wFormatTag = WAVE_FORMAT_PCM
		fmt.nChannels = 2
		fmt.nSamplesPerSec = self._rate
		fmt.wBitsPerSample = 16
		fmt.nBlockAlign = 4
		fmt.nAvgBytesPerSec = self._rate * 4
		fmt.cbSize = 0
		handle = ctypes.c_void_p()
		# WAVE_MAPPER (let Windows pick the default device) has been seen to
		# fail outright on some systems (reported on Windows 7) while opening
		# the first real device explicitly (device ID 0) works fine. Try
		# WAVE_MAPPER first since it respects the user's chosen default
		# device, then fall back to device 0 rather than giving up.
		result = None
		for deviceId in (WAVE_MAPPER, 0):
			try:
				result = _winmm.waveOutOpen(
					ctypes.byref(handle), deviceId, ctypes.byref(fmt),
					None, None, CALLBACK_NULL,
				)
			except Exception as e:
				log.warning(
					"Cloud Uploader: waveOutOpen raised for device %s: %s" % (deviceId, e)
				)
				result = None
			if result == MMSYSERR_NOERROR:
				break
			log.warning(
				"Cloud Uploader: waveOutOpen failed for device %s (result=%r), "
				% (deviceId, result)
				+ ("trying device 0 next" if deviceId == WAVE_MAPPER else "no more devices to try")
			)
		if result != MMSYSERR_NOERROR:
			# winmm's waveOut API won't open any device on this system at all
			# (seen on Windows 7, returning no usable MMRESULT for either
			# WAVE_MAPPER or device 0, with no exception either - the legacy
			# multimedia layer itself seems to be the problem, not a specific
			# device). Try playback through WASAPI instead, which is a
			# completely separate audio stack from winmm and already used
			# elsewhere in this add-on for computer-audio recording.
			try:
				self._startWasapi()
				return
			except Exception as wasapiError:
				log.warning(
					"Cloud Uploader: WASAPI playback fallback also failed: %s" % wasapiError
				)
			raise Exception(
				_("Could not open the audio playback device (error {code})").format(
					code=result if result is not None else _("device unavailable")
				)
			)
		self._handle = handle
		bufBytes = max(self._frameBytes, int(self._rate * self.BUFFER_MS / 1000.0) * self._frameBytes)
		self._headers = []
		self._buffers = []
		for _i in range(self.NUM_BUFFERS):
			buf = ctypes.create_string_buffer(bufBytes)
			header = WAVEHDR()
			header.lpData = ctypes.cast(buf, ctypes.c_void_p)
			header.dwBufferLength = bufBytes
			header.dwFlags = self.WHDR_DONE
			self._buffers.append(buf)
			self._headers.append(header)
		self._playing = True
		for header, buf in zip(self._headers, self._buffers):
			self._fillAndWrite(header, buf)

	def _startWasapi(self):
		"""Open the default playback device through WASAPI (same low-level
		path already used for computer-audio recording) instead of winmm.
		AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM lets the audio engine itself
		handle converting our fixed 16-bit/self._rate PCM to whatever
		format the device actually wants, so no resampling is needed here."""
		if comtypes is None:
			raise Exception("comtypes is unavailable")
		dummy = _LoopbackRecorder()
		dummy._buildInterfaces()
		try:
			comtypes.CoInitialize()
		except Exception:
			pass
		enumerator = comtypes.CoCreateInstance(
			_LoopbackRecorder.CLSID_MMDeviceEnumerator,
			interface=_LoopbackRecorder._IMMDeviceEnumerator,
			clsctx=comtypes.CLSCTX_ALL,
		)
		if _isNullPtr(enumerator):
			raise Exception("Could not create the audio device enumerator")
		device = enumerator.GetDefaultAudioEndpoint(0, 0)  # eRender, eConsole
		if _isNullPtr(device):
			raise Exception("No default playback device is available")
		clientPtr = device.Activate(
			ctypes.byref(_LoopbackRecorder.IID_IAudioClient), comtypes.CLSCTX_ALL, None
		)
		if _isNullPtr(clientPtr):
			raise Exception("The playback device did not return an audio client")
		client = ctypes.cast(_asVoidPtr(clientPtr), ctypes.POINTER(_LoopbackRecorder._IAudioClient))

		fmt = WAVEFORMATEX()
		fmt.wFormatTag = WAVE_FORMAT_PCM
		fmt.nChannels = 2
		fmt.nSamplesPerSec = self._rate
		fmt.wBitsPerSample = 16
		fmt.nBlockAlign = 4
		fmt.nAvgBytesPerSec = self._rate * 4
		fmt.cbSize = 0
		flags = (
			_LoopbackRecorder.AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM
			| _LoopbackRecorder.AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY
		)
		client.Initialize(
			_LoopbackRecorder.AUDCLNT_SHAREMODE_SHARED,
			flags,
			3 * 1000 * 1000, 0,
			ctypes.byref(fmt), None,
		)
		bufferFrameCount = _asInt(client.GetBufferSize())
		if bufferFrameCount <= 0:
			raise Exception("The playback device reported an empty buffer")
		renderPtr = client.GetService(ctypes.byref(_LoopbackRecorder.IID_IAudioRenderClient))
		if _isNullPtr(renderPtr):
			raise Exception("The audio client did not return a render client")
		renderClient = ctypes.cast(
			_asVoidPtr(renderPtr), ctypes.POINTER(_LoopbackRecorder._IAudioRenderClient)
		)

		self._wasapiEnumerator = enumerator
		self._wasapiDevice = device
		self._wasapiClient = client
		self._wasapiRenderClient = renderClient
		self._wasapiBufferFrames = bufferFrameCount
		self._usingWasapi = True

		# Pre-fill the whole buffer before Start() so playback doesn't open
		# on silence.
		chunk = self._renderChunk(bufferFrameCount * self._frameBytes)
		if chunk:
			numFrames = len(chunk) // self._frameBytes
			dataPtr = renderClient.GetBuffer(numFrames)
			if not _isNullPtr(dataPtr):
				ctypes.memmove(_asVoidPtr(dataPtr), chunk, len(chunk))
				renderClient.ReleaseBuffer(numFrames, 0)
		client.Start()
		self._playing = True
		log.info(
			"Cloud Uploader: preview playing via WASAPI fallback "
			"(winmm waveOut was unavailable on this system)"
		)

	def _pollWasapi(self):
		if not self._usingWasapi or self._wasapiClient is None:
			return
		padding = _asInt(self._wasapiClient.GetCurrentPadding())
		framesAvailable = self._wasapiBufferFrames - padding
		if framesAvailable <= 0:
			return
		chunk = self._renderChunk(framesAvailable * self._frameBytes)
		if not chunk:
			if padding == 0:
				self.stop()
			return
		numFrames = len(chunk) // self._frameBytes
		dataPtr = self._wasapiRenderClient.GetBuffer(numFrames)
		if _isNullPtr(dataPtr):
			return
		ctypes.memmove(_asVoidPtr(dataPtr), chunk, len(chunk))
		self._wasapiRenderClient.ReleaseBuffer(numFrames, 0)

	def poll(self):
		if not self._playing:
			return
		if self._usingWasapi:
			self._pollWasapi()
			return
		if self._handle is None:
			return
		for header, buf in zip(self._headers, self._buffers):
			if header.dwFlags & self.WHDR_DONE:
				if self._pos >= self._length:
					continue
				self._fillAndWrite(header, buf)
		if self._pos >= self._length and all(h.dwFlags & self.WHDR_DONE for h in self._headers):
			self.stop()

	def _fillAndWrite(self, header, buf):
		if self._handle is None:
			return
		bufBytes = header.dwBufferLength
		chunk = self._renderChunk(bufBytes)
		if not chunk:
			header.dwFlags = self.WHDR_DONE
			header.dwBufferLength = bufBytes
			return
		# Keep original capacity for later refills.
		capacity = len(buf)
		ctypes.memmove(buf, chunk, len(chunk))
		header.lpData = ctypes.cast(buf, ctypes.c_void_p)
		header.dwBufferLength = len(chunk)
		header.dwFlags = 0
		header.dwBytesRecorded = 0
		_winmm.waveOutUnprepareHeader(self._handle, ctypes.byref(header), ctypes.sizeof(header))
		_winmm.waveOutPrepareHeader(self._handle, ctypes.byref(header), ctypes.sizeof(header))
		_winmm.waveOutWrite(self._handle, ctypes.byref(header), ctypes.sizeof(header))
		# Restore capacity for next fill sizing.
		header.dwBufferLength = capacity

	def _renderChunk(self, nbytes):
		"""Build the next stereo PCM chunk with current gains applied."""
		import array
		need = nbytes - (nbytes % self._frameBytes)
		if need <= 0 or self._pos >= self._length:
			return b""
		end = min(self._pos + need, self._length)
		n = end - self._pos
		n -= n % self._frameBytes
		if n <= 0:
			return b""
		micFactor = 10.0 ** (self._micGain / 20.0)
		sysFactor = 10.0 ** (self._sysGain / 20.0)
		if self._micBase is not None and self._sysBase is not None:
			micSlice = self._micBase[self._pos:self._pos + n]
			sysSlice = self._sysBase[self._pos:self._pos + n]
			if audioop is not None:
				if abs(micFactor - 1.0) > 0.001:
					micSlice = audioop.mul(bytes(micSlice), 2, micFactor)
				else:
					micSlice = bytes(micSlice)
				if abs(sysFactor - 1.0) > 0.001:
					sysSlice = audioop.mul(bytes(sysSlice), 2, sysFactor)
				else:
					sysSlice = bytes(sysSlice)
				mixed = audioop.add(micSlice, sysSlice, 2)
			else:
				ma = array.array("h")
				ma.frombytes(bytes(micSlice))
				sa = array.array("h")
				sa.frombytes(bytes(sysSlice))
				out = array.array("h", [0] * len(ma))
				for i in range(len(ma)):
					v = int(ma[i] * micFactor + sa[i] * sysFactor)
					if v > 32767:
						v = 32767
					elif v < -32768:
						v = -32768
					out[i] = v
				mixed = out.tobytes()
			self._pos += n
			return mixed
		if self._single is not None:
			# Single track is always stereo PCM here (mono was upmixed in start()).
			src = self._single
			slice_ = src[self._pos:self._pos + n]
			factor = micFactor if abs(micFactor - 1.0) >= abs(sysFactor - 1.0) else sysFactor
			if abs(factor - 1.0) > 0.001 and audioop is not None:
				slice_ = audioop.mul(bytes(slice_), 2, factor)
			else:
				slice_ = bytes(slice_)
			self._pos += n
			return slice_
		self._pos = self._length
		return b""

	def stop(self):
		self._playing = False
		if self._usingWasapi:
			try:
				if self._wasapiClient is not None:
					self._wasapiClient.Stop()
			except Exception:
				pass
			self._wasapiClient = None
			self._wasapiRenderClient = None
			self._wasapiDevice = None
			self._wasapiEnumerator = None
			self._usingWasapi = False
			return
		if self._handle is None:
			return
		try:
			_winmm.waveOutReset(self._handle)
		except Exception:
			pass
		for header in self._headers:
			try:
				_winmm.waveOutUnprepareHeader(self._handle, ctypes.byref(header), ctypes.sizeof(header))
			except Exception:
				pass
		try:
			_winmm.waveOutClose(self._handle)
		except Exception:
			pass
		self._handle = None
		self._headers = []
		self._buffers = []


class RecordVoiceDialog(wx.Dialog):
	"""Lets the user record from the microphone, computer audio, or both
	at once. Silence removal, noise reduction, and normalizing only ever
	touch the microphone track. When both sources are recorded, mic
	silence is muted in place rather than cut, so the two tracks never
	drift out of sync; their relative volumes can still be balanced
	afterward. Preview always plays the current mixed file and keeps
	playback position across edits. A recording can be discarded or
	renamed here before it's uploaded or kept."""

	def __init__(self, parent, autoStart=False, preload=None):
		super().__init__(parent, title=_("Record voice"), style=wx.CAPTION)
		self._autoStart = bool(autoStart) and preload is None
		self._preload = preload
		self._alias = "nvdaCloudUploaderRec%d" % int(time.time() * 1000)
		self._previewLengthMs = 0
		self._recording = False
		self._hasRecording = False
		self._excludeNVDAActive = False
		self._playing = False
		self._previewPlayer = _StreamingPreviewPlayer()
		self._startTime = None
		self._startClockOffset = 0.0
		self._micRecorder = None
		self._sysRecorder = None
		self._outputPath = os.path.join(_getRecordingsFolder(), "%s.wav" % self._alias)
		self._previewPath = os.path.join(_getRecordingsFolder(), "%s_preview.wav" % self._alias)
		self._micOutputPath = os.path.join(_getRecordingsFolder(), "%s_mic.wav" % self._alias)
		self._sysOutputPath = os.path.join(_getRecordingsFolder(), "%s_system.wav" % self._alias)
		self._currentData = None
		self._currentChannels = 2
		self._mixSampleRate = 44100
		self._micData = None
		self._micChannels = None
		self._micSampwidth = 2
		self._micSamplerate = None
		self._sysData = None
		self._sysSamplerate = None
		# Pre-resampled stereo tracks (no gain). Volume changes only apply
		# gain + mix to these, which is far cheaper than resampling again.
		self._micMixBase = None
		self._sysMixBase = None
		self._undoStack = []
		self._redoStack = []
		try:
			self._micGainDb = float(config.conf["cloudUploader"]["micGainDb"])
		except Exception:
			self._micGainDb = 0.0
		try:
			self._sysGainDb = float(config.conf["cloudUploader"]["systemGainDb"])
		except Exception:
			self._sysGainDb = 0.0
		self._volumeApplyTimer = wx.Timer(self)
		self.Bind(wx.EVT_TIMER, self._onVolumeApplyTimer, self._volumeApplyTimer)
		self._pendingVolumeAnnounce = None
		self._mixBusy = False

		mainSizer = wx.BoxSizer(wx.VERTICAL)
		self.statusCtrl = wx.StaticText(self, label=_("Not recording. Press Record to begin."))
		mainSizer.Add(self.statusCtrl, flag=wx.ALL | wx.EXPAND, border=10)

		sourceSizer = wx.BoxSizer(wx.HORIZONTAL)
		sourceLabel = wx.StaticText(self, label=_("Record:"))
		sourceSizer.Add(sourceLabel, flag=wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, border=5)
		self._sourceModeKeys = [key for key, label in RECORD_SOURCE_MODES]
		sourceLabels = [label for key, label in RECORD_SOURCE_MODES]
		self.sourceChoice = wx.Choice(self, choices=sourceLabels)
		try:
			sourceIndex = self._sourceModeKeys.index(config.conf["cloudUploader"]["recordSourceMode"])
		except ValueError:
			sourceIndex = 0
		self.sourceChoice.SetSelection(sourceIndex)
		self.sourceChoice.Bind(wx.EVT_CHOICE, self.onSourceModeChanged)
		self._sourceMode = self._sourceModeKeys[sourceIndex]
		sourceSizer.Add(self.sourceChoice)
		mainSizer.Add(sourceSizer, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, border=10)

		micDeviceSizer = wx.BoxSizer(wx.HORIZONTAL)
		micDeviceLabel = wx.StaticText(self, label=_("Microphone device:"))
		micDeviceSizer.Add(micDeviceLabel, flag=wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, border=5)
		self._micDevices = _listInputDevices()
		micDeviceLabels = [name for devId, name in self._micDevices]
		self.micDeviceChoiceCtrl = wx.Choice(self, choices=micDeviceLabels)
		configuredMicId = config.conf["cloudUploader"]["micDeviceId"]
		micDeviceIndex = 0
		for i, (devId, devName) in enumerate(self._micDevices):
			if devId == configuredMicId:
				micDeviceIndex = i
				break
		self.micDeviceChoiceCtrl.SetSelection(micDeviceIndex)
		micDeviceSizer.Add(self.micDeviceChoiceCtrl)
		mainSizer.Add(micDeviceSizer, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, border=10)

		systemDeviceSizer = wx.BoxSizer(wx.HORIZONTAL)
		systemDeviceLabel = wx.StaticText(self, label=_("Computer audio comes from:"))
		systemDeviceSizer.Add(systemDeviceLabel, flag=wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, border=5)
		self._systemDevices = _listOutputDevices()
		systemDeviceLabels = [name for devId, name in self._systemDevices]
		self.systemDeviceChoiceCtrl = wx.Choice(self, choices=systemDeviceLabels)
		configuredSystemId = config.conf["cloudUploader"]["systemDeviceId"] or None
		systemDeviceIndex = 0
		for i, (devId, devName) in enumerate(self._systemDevices):
			if devId == configuredSystemId:
				systemDeviceIndex = i
				break
		self.systemDeviceChoiceCtrl.SetSelection(systemDeviceIndex)
		systemDeviceSizer.Add(self.systemDeviceChoiceCtrl)
		mainSizer.Add(systemDeviceSizer, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, border=10)

		self.separateTracksCheckbox = wx.CheckBox(
			self, label=_("Save microphone and computer audio as separate tracks")
		)
		self.separateTracksCheckbox.SetValue(config.conf["cloudUploader"]["saveSeparateTracks"])
		mainSizer.Add(self.separateTracksCheckbox, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, border=10)

		self.excludeNVDACheckbox = wx.CheckBox(
			self,
			label=_(
				"Exclude NVDA from computer audio "
				"(keeps NVDA speaking; recording omits NVDA audio)"
			),
		)
		self.excludeNVDACheckbox.SetValue(config.conf["cloudUploader"]["excludeNVDAAudio"])
		mainSizer.Add(self.excludeNVDACheckbox, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, border=10)

		self.saveDefaultsBtn = wx.Button(self, label=_("Save these settings for future recordings"))
		self.saveDefaultsBtn.Bind(wx.EVT_BUTTON, self.onSaveDefaults)
		mainSizer.Add(self.saveDefaultsBtn, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, border=10)

		# Created (and therefore reached by Tab) right after the setup
		# controls above, and before Record - not stranded in between
		# Record and whichever real action button happens to already be
		# enabled, which is where it ends up if it's created later: those
		# are all disabled until a recording exists, and Tab skips
		# disabled controls, so Cancel would be the very next stop after
		# Record regardless of where in the layout it's placed.
		cancelBtn = wx.Button(self, id=wx.ID_CANCEL, label=_("Cancel"))
		cancelBtn.Bind(wx.EVT_BUTTON, self.onCancel)
		mainSizer.Add(cancelBtn, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.ALIGN_CENTER, border=10)

		self.recordBtn = wx.Button(self, label=_("&Record"))
		self.recordBtn.Bind(wx.EVT_BUTTON, self.onRecordToggle)
		mainSizer.Add(self.recordBtn, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, border=10)

		self.previewBtn = wx.Button(self, label=_("&Preview"))
		self.previewBtn.Bind(wx.EVT_BUTTON, self.onPreviewToggle)
		self.previewBtn.Disable()
		mainSizer.Add(self.previewBtn, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, border=10)

		manageSizer = wx.BoxSizer(wx.HORIZONTAL)
		self.removeBtn = wx.Button(self, label=_("Re&move recording"))
		self.removeBtn.Bind(wx.EVT_BUTTON, self.onRemoveRecording)
		self.removeBtn.Disable()
		manageSizer.Add(self.removeBtn, flag=wx.RIGHT, border=10)
		self.renameBtn = wx.Button(self, label=_("R&ename recording"))
		self.renameBtn.Bind(wx.EVT_BUTTON, self.onRenameRecording)
		self.renameBtn.Disable()
		manageSizer.Add(self.renameBtn)
		mainSizer.Add(manageSizer, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.ALIGN_CENTER, border=10)

		silenceSizer = wx.BoxSizer(wx.HORIZONTAL)
		silenceLabel = wx.StaticText(self, label=_("Silence removal (microphone only):"))
		silenceSizer.Add(silenceLabel, flag=wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, border=5)
		self._sensitivityKeys = ["light", "medium", "aggressive"]
		sensitivityLabels = [
			_("Light"),
			_("Medium"),
			_("Aggressive"),
		]
		self.sensitivityChoice = wx.Choice(self, choices=sensitivityLabels)
		try:
			sensitivityIndex = self._sensitivityKeys.index(config.conf["cloudUploader"]["silenceSensitivity"])
		except ValueError:
			sensitivityIndex = 1
		self.sensitivityChoice.SetSelection(sensitivityIndex)
		self.sensitivityChoice.Bind(wx.EVT_CHOICE, self.onSensitivityChanged)
		self.sensitivityChoice.Disable()
		silenceSizer.Add(self.sensitivityChoice, flag=wx.RIGHT, border=10)
		self.silenceBtn = wx.Button(self, label=_("Remove si&lence"))
		self.silenceBtn.Bind(wx.EVT_BUTTON, self.onRemoveSilence)
		self.silenceBtn.Disable()
		silenceSizer.Add(self.silenceBtn)
		mainSizer.Add(silenceSizer, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.ALIGN_CENTER, border=10)

		noiseSizer = wx.BoxSizer(wx.HORIZONTAL)
		noiseLabel = wx.StaticText(self, label=_("Noise reduction sensitivity (microphone only):"))
		noiseSizer.Add(noiseLabel, flag=wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, border=5)
		self._noiseSensitivityKeys = ["light", "medium", "aggressive"]
		noiseSensitivityLabels = [
			_("Light"),
			_("Medium"),
			_("Aggressive"),
		]
		self.noiseSensitivityChoice = wx.Choice(self, choices=noiseSensitivityLabels)
		try:
			noiseSensitivityIndex = self._noiseSensitivityKeys.index(
				config.conf["cloudUploader"]["noiseReductionSensitivity"]
			)
		except ValueError:
			noiseSensitivityIndex = 1
		self.noiseSensitivityChoice.SetSelection(noiseSensitivityIndex)
		self.noiseSensitivityChoice.Bind(wx.EVT_CHOICE, self.onNoiseSensitivityChanged)
		self.noiseSensitivityChoice.Disable()
		noiseSizer.Add(self.noiseSensitivityChoice, flag=wx.RIGHT, border=10)
		self.noiseBtn = wx.Button(self, label=_("Re&duce noise"))
		self.noiseBtn.Bind(wx.EVT_BUTTON, self.onReduceNoise)
		self.noiseBtn.Disable()
		noiseSizer.Add(self.noiseBtn)
		mainSizer.Add(noiseSizer, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.ALIGN_CENTER, border=10)

		gainSizer = wx.BoxSizer(wx.HORIZONTAL)
		self.normalizeBtn = wx.Button(self, label=_("&Normalize volume"))
		self.normalizeBtn.Bind(wx.EVT_BUTTON, self.onNormalize)
		self.normalizeBtn.Disable()
		gainSizer.Add(self.normalizeBtn, flag=wx.ALL, border=5)
		self.undoBtn = wx.Button(self, label=_("Undo (Ctrl+Z)"))
		self.undoBtn.Bind(wx.EVT_BUTTON, self.onUndo)
		self.undoBtn.Disable()
		gainSizer.Add(self.undoBtn, flag=wx.ALL, border=5)
		self.redoBtn = wx.Button(self, label=_("Redo (Ctrl+Y)"))
		self.redoBtn.Bind(wx.EVT_BUTTON, self.onRedo)
		self.redoBtn.Disable()
		gainSizer.Add(self.redoBtn, flag=wx.ALL, border=5)
		mainSizer.Add(gainSizer, flag=wx.ALIGN_CENTER)

		balanceSizer = wx.BoxSizer(wx.VERTICAL)
		micVolSizer = wx.BoxSizer(wx.HORIZONTAL)
		micVolLabel = wx.StaticText(self, label=_("Microphone volume:"))
		micVolSizer.Add(micVolLabel, flag=wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, border=5)
		self.micVolumeSlider = wx.Slider(
			self, minValue=-20, maxValue=20, value=int(round(self._micGainDb)), style=wx.SL_HORIZONTAL
		)
		# Only apply the expensive mix rewrite when the user finishes moving
		# the slider (or after a short idle), not on every intermediate tick.
		self.micVolumeSlider.Bind(wx.EVT_SLIDER, self.onMicVolumeDragging)
		self.micVolumeSlider.Bind(wx.EVT_SCROLL_CHANGED, self.onMicVolumeChanged)
		micVolSizer.Add(self.micVolumeSlider, flag=wx.EXPAND, proportion=1)
		balanceSizer.Add(micVolSizer, flag=wx.EXPAND | wx.BOTTOM, border=5)
		sysVolSizer = wx.BoxSizer(wx.HORIZONTAL)
		sysVolLabel = wx.StaticText(self, label=_("Computer audio volume:"))
		sysVolSizer.Add(sysVolLabel, flag=wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, border=5)
		self.systemVolumeSlider = wx.Slider(
			self, minValue=-20, maxValue=20, value=int(round(self._sysGainDb)), style=wx.SL_HORIZONTAL
		)
		self.systemVolumeSlider.Bind(wx.EVT_SLIDER, self.onSystemVolumeDragging)
		self.systemVolumeSlider.Bind(wx.EVT_SCROLL_CHANGED, self.onSystemVolumeChanged)
		sysVolSizer.Add(self.systemVolumeSlider, flag=wx.EXPAND, proportion=1)
		balanceSizer.Add(sysVolSizer, flag=wx.EXPAND)
		mainSizer.Add(balanceSizer, flag=wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, border=10)

		actionBtnSizer = wx.BoxSizer(wx.HORIZONTAL)
		self.uploadSaveBtn = wx.Button(self, label=_("Upload and Sa&ve"))
		self.uploadSaveBtn.Disable()
		self.uploadSaveBtn.Bind(wx.EVT_BUTTON, self.onUploadAndSave)
		actionBtnSizer.Add(self.uploadSaveBtn, flag=wx.RIGHT, border=10)
		self.uploadNoSaveBtn = wx.Button(self, label=_("Upload &Without Saving"))
		self.uploadNoSaveBtn.Disable()
		self.uploadNoSaveBtn.Bind(wx.EVT_BUTTON, self.onUploadWithoutSaving)
		actionBtnSizer.Add(self.uploadNoSaveBtn, flag=wx.RIGHT, border=10)
		self.keepBtn = wx.Button(self, label=_("&Keep Without Uploading"))
		self.keepBtn.Disable()
		self.keepBtn.Bind(wx.EVT_BUTTON, self.onKeepWithoutUploading)
		actionBtnSizer.Add(self.keepBtn)
		mainSizer.Add(actionBtnSizer, flag=wx.ALL | wx.ALIGN_CENTER, border=10)

		self.SetSizerAndFit(mainSizer)
		self.SetSize((420, self.GetSize().GetHeight()))
		self.SetEscapeId(wx.ID_CANCEL)
		self.Bind(wx.EVT_CHAR_HOOK, self._onCharHook)
		self.Bind(wx.EVT_CLOSE, self.onCancel)

		idUndo = wx.NewIdRef()
		idRedo = wx.NewIdRef()
		self.Bind(wx.EVT_MENU, self.onUndo, id=idUndo)
		self.Bind(wx.EVT_MENU, self.onRedo, id=idRedo)
		self.SetAcceleratorTable(wx.AcceleratorTable([
			(wx.ACCEL_CTRL, ord("Z"), idUndo),
			(wx.ACCEL_CTRL, ord("Y"), idRedo),
		]))

		self._timer = wx.Timer(self)
		self.Bind(wx.EVT_TIMER, self._onTimer, self._timer)
		self._previewTimer = wx.Timer(self)
		self.Bind(wx.EVT_TIMER, self._onPreviewTimer, self._previewTimer)

		self._updateSourceControls()
		self.recordBtn.SetFocus()
		# Start capture on the next event-loop turn so the dialog is fully
		# shown and focused before devices open and "Now recording" is spoken.
		if self._autoStart:
			wx.CallAfter(self._startRecording)
		elif self._preload is not None:
			# Background (headless) recording already captured; load it
			# once the dialog is on screen so controls enable correctly.
			wx.CallAfter(self._applyPreload, self._preload)

	def _applyPreload(self, preload):
		"""Applies a recording that was captured outside this dialog (e.g.
		via the headless background recording toggle) so the usual post-record
		controls are available immediately."""
		try:
			sourceMode = preload.get("sourceMode") or "mic"
			if sourceMode in self._sourceModeKeys:
				self.sourceChoice.SetSelection(self._sourceModeKeys.index(sourceMode))
			self._sourceMode = sourceMode
			self.separateTracksCheckbox.SetValue(bool(preload.get("separate")))
			if preload.get("outPath"):
				self._outputPath = preload["outPath"]
			if preload.get("micPath"):
				self._micOutputPath = preload["micPath"]
			if preload.get("sysPath"):
				self._sysOutputPath = preload["sysPath"]
			self._stopProcessDone(
				preload.get("micData"),
				preload.get("micChannels"),
				preload.get("micSampwidth") or 2,
				preload.get("micRate"),
				preload.get("sysData"),
				preload.get("sysRate"),
				preload.get("mixBaseMic"),
				preload.get("mixBaseSys"),
				preload.get("current"),
				preload.get("channels") or 2,
				preload.get("mixRate") or 44100,
			)
		except Exception as e:
			log.error("Cloud Uploader: could not load background recording: %s" % e)
			gui.messageBox(
				_("Could not load the recording: {error}").format(error=e),
				_("Recording error"),
				wx.OK | wx.ICON_ERROR,
				self,
			)

	def _onCharHook(self, evt):
		if evt.GetKeyCode() == wx.WXK_ESCAPE:
			self.onCancel(evt)
			return
		evt.Skip()

	def _updateSourceControls(self):
		# Once a recording has been made in this dialog, keep the source
		# and device pickers locked. Changing them after the fact would
		# leave the already-captured data mismatched with the UI, and the
		# user asked not to see those controls as editable after recording.
		locked = self._recording or self._hasRecording
		key = self._sourceModeKeys[self.sourceChoice.GetSelection()]
		self.sourceChoice.Enable(not locked)
		self.micDeviceChoiceCtrl.Enable(key in ("mic", "both") and not locked)
		self.systemDeviceChoiceCtrl.Enable(key in ("computer", "both") and not locked)
		self.separateTracksCheckbox.Enable(key == "both" and not locked)
		try:
			self.excludeNVDACheckbox.Enable(key in ("computer", "both") and not locked)
		except RuntimeError:
			pass
		# Volume balance applies when recording both; editable before and
		# after capture so defaults can be set, and the live mix adjusted.
		volEnabled = key == "both" and not self._recording
		try:
			self.micVolumeSlider.Enable(volEnabled)
			self.systemVolumeSlider.Enable(volEnabled)
			self.saveDefaultsBtn.Enable(not locked)
		except RuntimeError:
			pass

	def onSourceModeChanged(self, evt):
		self._updateSourceControls()

	def onSaveDefaults(self, evt):
		"""Writes the current source/device/separate-tracks/volume choices to
		config so the next recording dialog opens with the same values,
		without needing to start a recording first."""
		sourceKey = self._sourceModeKeys[self.sourceChoice.GetSelection()]
		config.conf["cloudUploader"]["recordSourceMode"] = sourceKey
		config.conf["cloudUploader"]["micDeviceId"] = self._micDevices[self.micDeviceChoiceCtrl.GetSelection()][0]
		systemDeviceId = self._systemDevices[self.systemDeviceChoiceCtrl.GetSelection()][0]
		config.conf["cloudUploader"]["systemDeviceId"] = systemDeviceId or ""
		config.conf["cloudUploader"]["saveSeparateTracks"] = self.separateTracksCheckbox.GetValue()
		config.conf["cloudUploader"]["excludeNVDAAudio"] = self.excludeNVDACheckbox.GetValue()
		config.conf["cloudUploader"]["micGainDb"] = float(self.micVolumeSlider.GetValue())
		config.conf["cloudUploader"]["systemGainDb"] = float(self.systemVolumeSlider.GetValue())
		self._micGainDb = float(self.micVolumeSlider.GetValue())
		self._sysGainDb = float(self.systemVolumeSlider.GetValue())
		ui.message(_("Settings saved for future recordings"))

	def onRecordToggle(self, evt):
		if self._recording:
			self._stopRecording()
		else:
			self._startRecording()

	def _startRecording(self):
		self._stopPreview()
		sourceKey = self._sourceModeKeys[self.sourceChoice.GetSelection()]
		config.conf["cloudUploader"]["recordSourceMode"] = sourceKey
		deviceId = self._micDevices[self.micDeviceChoiceCtrl.GetSelection()][0]
		config.conf["cloudUploader"]["micDeviceId"] = deviceId
		systemDeviceId = self._systemDevices[self.systemDeviceChoiceCtrl.GetSelection()][0]
		config.conf["cloudUploader"]["systemDeviceId"] = systemDeviceId or ""
		config.conf["cloudUploader"]["saveSeparateTracks"] = self.separateTracksCheckbox.GetValue()
		preferMono = config.conf["cloudUploader"]["micPreferMono"]

		micRecorder = None
		sysRecorder = None
		usedFallbackMicDevice = False
		usedFallbackSystemDevice = False
		micOpenError = None
		sysOpenError = None
		# Open each requested device on its own, so that in "both" mode one
		# device failing doesn't take the other down with it - previously
		# any single failure here aborted the whole recording even when the
		# other device was perfectly fine to use.
		if sourceKey in ("mic", "both"):
			try:
				micRecorder = _WaveInRecorder(deviceId=deviceId, preferMono=preferMono)
				micRecorder.open()
				usedFallbackMicDevice = micRecorder.usedFallbackDevice
			except Exception as e:
				log.error("Cloud Uploader: could not open microphone: %s" % e)
				micOpenError = e
				micRecorder = None
		if sourceKey in ("computer", "both"):
			try:
				excludePid = None
				if bool(self.excludeNVDACheckbox.GetValue()):
					excludePid = os.getpid()
				sysRecorder = _LoopbackRecorder(
					deviceId=systemDeviceId, excludeProcessId=excludePid
				)
				sysRecorder.open()
				usedFallbackSystemDevice = sysRecorder.usedFallbackDevice
			except Exception as e:
				log.error("Cloud Uploader: could not open computer audio device: %s" % e)
				sysOpenError = e
				sysRecorder = None

		if sourceKey == "both" and (micRecorder is None or sysRecorder is None) and (micRecorder is not None or sysRecorder is not None):
			# Only one side failed to open - record with the other instead
			# of failing the whole recording.
			sourceKey = "mic" if micRecorder is not None else "computer"
			failedWhat = _("the microphone") if micRecorder is None else _("computer audio")
			ui.message(_("Could not open {device}, recording the other source only").format(device=failedWhat))
		elif sourceKey == "mic" and micRecorder is None:
			gui.messageBox(
				_("Could not start recording: {error}").format(error=micOpenError),
				_("Recording error"), wx.OK | wx.ICON_ERROR, self,
			)
			return
		elif sourceKey == "computer" and sysRecorder is None:
			gui.messageBox(
				_("Could not start recording: {error}").format(error=sysOpenError),
				_("Recording error"), wx.OK | wx.ICON_ERROR, self,
			)
			return
		elif sourceKey == "both" and micRecorder is None and sysRecorder is None:
			gui.messageBox(
				_("Could not start recording: {error}").format(error=micOpenError or sysOpenError),
				_("Recording error"), wx.OK | wx.ICON_ERROR, self,
			)
			return

		sysStartClock = None
		micStartClock = None
		startErrors = {}
		try:
			if sysRecorder is not None and micRecorder is not None:
				# Calling startCapture() one after another means the second
				# device isn't even told to start until the first device's
				# blocking Win32/WASAPI start call has fully finished
				# internally, which can be several ms on its own. Releasing
				# both from a shared barrier lets the two blocking calls
				# actually overlap - each one runs on its own thread and
				# releases the GIL while it blocks - so the real hardware
				# start times land much closer together than calling them
				# sequentially ever could.
				barrier = threading.Barrier(2)

				def _startSys():
					try:
						barrier.wait()
						sysRecorder.startCapture()
					except Exception as e:
						startErrors["sys"] = e
					finally:
						nonlocal sysStartClock
						sysStartClock = time.perf_counter()

				def _startMic():
					try:
						barrier.wait()
						micRecorder.startCapture()
					except Exception as e:
						startErrors["mic"] = e
					finally:
						nonlocal micStartClock
						micStartClock = time.perf_counter()

				sysThread = threading.Thread(target=_startSys)
				micThread = threading.Thread(target=_startMic)
				sysThread.start()
				micThread.start()
				sysThread.join()
				micThread.join()
				if "mic" in startErrors and "sys" in startErrors:
					raise startErrors["mic"]
				if "mic" in startErrors:
					log.error("Cloud Uploader: could not start microphone capture: %s" % startErrors["mic"])
					try:
						micRecorder.abort()
					except Exception:
						pass
					micRecorder = None
					sourceKey = "computer"
					ui.message(_("Could not start the microphone, recording computer audio only"))
				elif "sys" in startErrors:
					log.error("Cloud Uploader: could not start computer audio capture: %s" % startErrors["sys"])
					try:
						sysRecorder.abort()
					except Exception:
						pass
					sysRecorder = None
					sourceKey = "mic"
					ui.message(_("Could not start computer audio, recording the microphone only"))
			elif sysRecorder is not None:
				sysRecorder.startCapture()
				sysStartClock = time.perf_counter()
			elif micRecorder is not None:
				micRecorder.startCapture()
				micStartClock = time.perf_counter()
		except Exception as e:
			log.error("Cloud Uploader: could not start capture: %s" % e)
			for rec in (micRecorder, sysRecorder):
				if rec is not None:
					try:
						rec.abort()
					except Exception:
						pass
			gui.messageBox(
				_("Could not start recording: {error}").format(error=e),
				_("Recording error"),
				wx.OK | wx.ICON_ERROR,
				self,
			)
			return

		self._micRecorder = micRecorder
		self._sysRecorder = sysRecorder
		# Measured directly from when each device's capture actually began,
		# rather than inferred later from recorded length - that inference
		# also picks up drift from stop() being called on the two recorders
		# one after another, not just from the start-time gap.
		if micStartClock is not None and sysStartClock is not None:
			self._startClockOffset = micStartClock - sysStartClock
		else:
			self._startClockOffset = 0.0
		self._micStartClock = micStartClock
		self._sysStartClock = sysStartClock
		self._sourceMode = sourceKey
		self._recording = True
		# Persist exclude-NVDA preference (actual exclusion is done in
		# _LoopbackRecorder via process-loopback, not by muting NVDA).
		excludeNVDA = bool(self.excludeNVDACheckbox.GetValue())
		config.conf["cloudUploader"]["excludeNVDAAudio"] = excludeNVDA
		self._excludeNVDAActive = bool(excludeNVDA and sourceKey in ("computer", "both"))
		self._hasRecording = False
		self._undoStack = []
		self._redoStack = []
		self._micGainDb = float(self.micVolumeSlider.GetValue())
		self._sysGainDb = float(self.systemVolumeSlider.GetValue())
		self._volumeDirty = False
		self._startTime = time.time()
		self.recordBtn.SetLabel(_("&Stop"))
		self.sourceChoice.Disable()
		self.micDeviceChoiceCtrl.Disable()
		self.systemDeviceChoiceCtrl.Disable()
		self.separateTracksCheckbox.Disable()
		try:
			self.excludeNVDACheckbox.Disable()
		except RuntimeError:
			pass
		self.saveDefaultsBtn.Disable()
		self.previewBtn.Disable()
		self.normalizeBtn.Disable()
		self.sensitivityChoice.Disable()
		self.silenceBtn.Disable()
		self.noiseSensitivityChoice.Disable()
		self.noiseBtn.Disable()
		self.undoBtn.Disable()
		self.redoBtn.Disable()
		self.micVolumeSlider.Disable()
		self.systemVolumeSlider.Disable()
		self.uploadSaveBtn.Disable()
		self.uploadNoSaveBtn.Disable()
		self.keepBtn.Disable()
		self.removeBtn.Disable()
		self.renameBtn.Disable()
		self.statusCtrl.SetLabel(_("Recording... 0:00"))
		self.recordBtn.SetFocus()
		if usedFallbackMicDevice and usedFallbackSystemDevice:
			ui.message(_("The selected microphone and computer audio device weren't available, using the system defaults instead"))
		elif usedFallbackMicDevice:
			ui.message(_("The selected microphone wasn't available, using the system default instead"))
		elif usedFallbackSystemDevice:
			ui.message(_("The selected computer audio device wasn't available, using the system default instead"))
		elif getattr(self, "_excludeNVDAActive", False):
			if sysRecorder is not None and getattr(sysRecorder, "usedProcessLoopback", False):
				ui.message(_("Now recording (NVDA audio excluded from capture)"))
			else:
				ui.message(_(
					"Now recording. Could not exclude NVDA from computer audio "
					"(process loopback unavailable); NVDA will be included in the recording."
				))
		else:
			ui.message(_("Now recording"))
		self._timer.Start(50)

	def _stopRecording(self):
		self._timer.Stop()
		self._excludeNVDAActive = False
		self.recordBtn.Disable()
		self.statusCtrl.SetLabel(_("Processing recording, please wait..."))
		ui.message(_("Processing recording, please wait..."))
		try:
			micRaw = self._micRecorder.stop() if self._micRecorder else None
			micStopClock = time.perf_counter()
			sysRaw = self._sysRecorder.stop() if self._sysRecorder else None
			sysStopClock = time.perf_counter()
			micChannels = self._micRecorder.channels if self._micRecorder else None
			micRate = self._micRecorder.samplerate if self._micRecorder else None
			micSampwidth = (self._micRecorder.bitspersample // 8) if self._micRecorder else 2
			sysRate = self._sysRecorder.samplerate if self._sysRecorder else None
			micWallDuration = (
				(micStopClock - self._micStartClock)
				if (self._micRecorder and self._micStartClock is not None) else None
			)
			sysWallDuration = (
				(sysStopClock - self._sysStartClock)
				if (self._sysRecorder and self._sysStartClock is not None) else None
			)
		except Exception as e:
			log.error("Cloud Uploader: could not stop recording: %s" % e)
			self._recording = False
			self.recordBtn.Enable()
			self.recordBtn.SetLabel(_("&Record"))
			self.statusCtrl.SetLabel(_("Not recording. Press Record to begin."))
			gui.messageBox(
				_("Could not save the recording: {error}").format(error=e),
				_("Recording error"),
				wx.OK | wx.ICON_ERROR,
				self,
			)
			return
		sysUsedProcessLoopback = bool(self._sysRecorder and getattr(self._sysRecorder, "usedProcessLoopback", False))
		sysFellBackFromProcessLoopback = bool(
			self._sysRecorder and getattr(self._sysRecorder, "_fellBackFromProcessLoopback", False)
		)
		if sysUsedProcessLoopback and not sysRaw:
			# The exclusion activated fine (no error was raised), but the
			# stream never actually delivered any audio - tell the user
			# plainly instead of handing them a silently empty recording.
			log.warning("Cloud Uploader: process-loopback recording ended with no computer audio captured")
			ui.message(_(
				"Warning: no computer audio was captured, even though NVDA exclusion was on. "
				"That part of the recording may be silent - check the debug log for details."
			))
		elif sysFellBackFromProcessLoopback:
			# The exclusion stream went dead partway through and this
			# recording switched to ordinary loopback to avoid coming back
			# empty - the computer audio is real, but NVDA's own speech is
			# in it for whatever part used the fallback.
			log.warning("Cloud Uploader: this recording fell back to normal loopback mid-way (NVDA audio included)")
			ui.message(_(
				"Note: NVDA exclusion stopped working partway through this recording, "
				"so NVDA's own speech may be included in the computer audio."
			))
		self._recording = False
		self._micRecorder = None
		self._sysRecorder = None
		# Alignment, mix and disk write all run off the UI thread so Stop
		# returns immediately after the devices are closed.
		args = (
			micRaw, micChannels, micSampwidth, micRate,
			sysRaw, sysRate,
			self._sourceMode, self.separateTracksCheckbox.GetValue(),
			self._outputPath, self._micOutputPath, self._sysOutputPath,
			self._startClockOffset, micWallDuration, sysWallDuration,
		)
		threading.Thread(target=self._stopProcessThread, args=args, daemon=True).start()

	def _stopProcessThread(
		self, micRaw, micChannels, micSampwidth, micRate,
		sysRaw, sysRate, sourceMode, separate, outPath, micPath, sysPath,
		startClockOffset, micWallDuration=None, sysWallDuration=None,
	):
		try:
			result = _processCapturedAudio(
				micRaw, micChannels, micSampwidth, micRate,
				sysRaw, sysRate, sourceMode, separate,
				outPath, micPath, sysPath, startClockOffset,
				micWallDuration, sysWallDuration,
			)
		except Exception as e:
			log.error("Cloud Uploader: could not process recording: %s" % e)
			wx.CallAfter(self._stopProcessFailed, str(e))
			return
		wx.CallAfter(
			self._stopProcessDone,
			result["micData"], result["micChannels"], result["micSampwidth"], result["micRate"],
			result["sysData"], result["sysRate"],
			result["mixBaseMic"], result["mixBaseSys"], result["current"],
			result["channels"], result["mixRate"],
		)

	def _stopProcessFailed(self, errorDetail):
		self.recordBtn.Enable()
		self.recordBtn.SetLabel(_("&Record"))
		self.statusCtrl.SetLabel(_("Not recording. Press Record to begin."))
		gui.messageBox(
			_("Could not save the recording: {error}").format(error=errorDetail),
			_("Recording error"),
			wx.OK | wx.ICON_ERROR,
			self,
		)

	def _stopProcessDone(
		self, micData, micChannels, micSampwidth, micRate,
		sysData, sysRate, mixBaseMic, mixBaseSys, current, channels, mixRate,
	):
		self._micData = micData
		self._micChannels = micChannels
		self._micSampwidth = micSampwidth
		self._micSamplerate = micRate
		self._sysData = sysData
		self._sysSamplerate = sysRate
		self._micMixBase = mixBaseMic
		self._sysMixBase = mixBaseSys
		self._currentData = current
		self._currentChannels = channels
		self._mixSampleRate = mixRate
		self._volumeDirty = abs(self._micGainDb) > 0.001 or abs(self._sysGainDb) > 0.001
		self._hasRecording = True
		self.recordBtn.Enable()
		self.recordBtn.SetLabel(_("&Record again"))
		self._updateSourceControls()
		self.previewBtn.Enable()
		self.removeBtn.Enable()
		self.renameBtn.Enable()
		self.uploadSaveBtn.Enable()
		self.uploadNoSaveBtn.Enable()
		self.keepBtn.Enable()
		hasMic = self._micData is not None
		hasSys = self._sysData is not None
		hasBoth = hasMic and hasSys
		self.normalizeBtn.Enable(hasMic or hasSys)
		self.sensitivityChoice.Enable(hasMic)
		self.silenceBtn.Enable(hasMic)
		self.noiseSensitivityChoice.Enable(hasMic)
		self.noiseBtn.Enable(hasMic)
		self.micVolumeSlider.Enable(hasBoth)
		self.systemVolumeSlider.Enable(hasBoth)
		clipSeconds = self._clipSeconds()
		minutes, seconds = divmod(int(clipSeconds), 60)
		self.statusCtrl.SetLabel(
			_("Recording complete, length {m}:{s:02d}").format(m=minutes, s=seconds)
		)
		ui.message(_("Recording stopped"))
		self.previewBtn.SetFocus()

	def _clipSeconds(self):
		if not self._currentData or not self._mixSampleRate:
			return 0.0
		return (len(self._currentData) // (self._currentChannels * 2)) / float(self._mixSampleRate)

	def _invalidateMixBases(self):
		self._micMixBase = None
		self._sysMixBase = None

	def _recomputeCurrentData(self):
		"""Rebuilds self._currentData from mic/sys tracks + balance gains.
		Uses cached pre-resampled bases when available so volume changes
		do not repeat expensive resampling."""
		mixBaseMic, mixBaseSys, current, channels, mixRate = _buildMix(
			self._micData, self._micChannels, self._micSamplerate,
			self._sysData, self._sysSamplerate,
			self._micGainDb, self._sysGainDb,
			micBase=self._micMixBase, sysBase=self._sysMixBase,
		)
		self._micMixBase = mixBaseMic
		self._sysMixBase = mixBaseSys
		self._currentData = current
		self._currentChannels = channels
		self._mixSampleRate = mixRate

	def _writeAllOutputs(self):
		self._writeMixedFile()
		if self._sourceMode == "both" and self.separateTracksCheckbox.GetValue():
			self._writeMicFile()
			self._writeSysFile()

	def _writeMixedFile(self):
		_removeIfExists(self._outputPath)
		_writeWavRaw(self._outputPath, self._currentData, self._currentChannels, 2, self._mixSampleRate)

	def _writeMicFile(self):
		if self._micData is None:
			return
		_removeIfExists(self._micOutputPath)
		_writeWavRaw(self._micOutputPath, self._micData, self._micChannels, self._micSampwidth, self._micSamplerate)

	def _writeSysFile(self):
		if self._sysData is None:
			return
		_removeIfExists(self._sysOutputPath)
		_writeWavRaw(self._sysOutputPath, self._sysData, 2, 2, self._sysSamplerate)

	def onSensitivityChanged(self, evt):
		key = self._sensitivityKeys[self.sensitivityChoice.GetSelection()]
		config.conf["cloudUploader"]["silenceSensitivity"] = key

	def onRemoveSilence(self, evt):
		if self._micData is None:
			return
		key = self._sensitivityKeys[self.sensitivityChoice.GetSelection()]
		preset = SILENCE_PRESETS.get(key, SILENCE_PRESETS["medium"])
		wasPlaying, posMs = self._pausePreviewForEdit()
		bothTracks = self._sysData is not None
		if bothTracks:
			# Never trim when a computer-audio track was recorded alongside
			# the microphone - cutting the mic would pull it out of sync.
			processed, affectedSeconds = _muteSilence(
				self._micData, self._micChannels, self._micSampwidth, self._micSamplerate, **preset
			)
		else:
			processed, affectedSeconds = _removeSilence(
				self._micData, self._micChannels, self._micSampwidth, self._micSamplerate, **preset
			)
		if affectedSeconds < 0.1:
			ui.message(_("No silence found to remove at this sensitivity"))
			self._resumePreviewIfNeeded(wasPlaying, posMs)
			return
		self._pushUndo()
		self._micData = processed
		self._invalidateMixBases()
		self._recomputeCurrentData()
		self._writeAllOutputs()
		clipSeconds = self._clipSeconds()
		minutes, seconds = divmod(int(clipSeconds), 60)
		if bothTracks:
			self.statusCtrl.SetLabel(
				_("Muted {seconds:.1f} seconds of silence in the microphone track. Length {m}:{s:02d}").format(
					seconds=affectedSeconds, m=minutes, s=seconds
				)
			)
			ui.message(_("Muted {seconds:.1f} seconds of silence in the microphone track").format(seconds=affectedSeconds))
		else:
			self.statusCtrl.SetLabel(
				_("Removed {removed:.1f} seconds of silence. Length {m}:{s:02d}").format(
					removed=affectedSeconds, m=minutes, s=seconds
				)
			)
			ui.message(_("Removed {removed:.1f} seconds of silence").format(removed=affectedSeconds))
		self.silenceBtn.SetFocus()
		self._resumePreviewIfNeeded(wasPlaying, posMs)

	def onNoiseSensitivityChanged(self, evt):
		key = self._noiseSensitivityKeys[self.noiseSensitivityChoice.GetSelection()]
		config.conf["cloudUploader"]["noiseReductionSensitivity"] = key

	def onReduceNoise(self, evt):
		self._runNoiseReduction(auto=False)

	def _runNoiseReduction(self, auto=False):
		if self._micData is None:
			return
		wasPlaying, posMs = self._pausePreviewForEdit()
		key = self._noiseSensitivityKeys[self.noiseSensitivityChoice.GetSelection()]
		self._pushUndo()
		self._setEditingControlsEnabled(False)
		dataSnapshot = bytearray(self._micData)
		channels, sampwidth, samplerate = self._micChannels, self._micSampwidth, self._micSamplerate
		ffmpegPath = _findFfmpeg()
		if ffmpegPath:
			if not auto:
				self.statusCtrl.SetLabel(_("Reducing noise..."))
				ui.message(_("Reducing noise..."))
			thread = threading.Thread(
				target=self._reduceNoiseFfmpegThread,
				args=(ffmpegPath, dataSnapshot, channels, sampwidth, samplerate, key, wasPlaying, posMs),
				daemon=True,
			)
		else:
			# No ffmpeg: fall back to a pure-Python spectral subtraction.
			# It works, but running an FFT per analysis window in
			# interpreted Python is far slower than ffmpeg's compiled
			# afftdn filter, so this can take noticeably longer - said
			# up front rather than leaving the wait unexplained.
			preset = NOISE_REDUCTION_PRESETS.get(key, NOISE_REDUCTION_PRESETS["medium"])
			if not auto:
				self.statusCtrl.SetLabel(_("Reducing noise, please wait (slower without ffmpeg)..."))
				ui.message(_("Reducing noise, please wait, this may take a while without ffmpeg installed..."))
			thread = threading.Thread(
				target=self._reduceNoisePurePythonThread,
				args=(dataSnapshot, channels, sampwidth, samplerate, preset, wasPlaying, posMs),
				daemon=True,
			)
		thread.start()

	def _reduceNoiseFfmpegThread(self, ffmpegPath, dataSnapshot, channels, sampwidth, samplerate, key, wasPlaying, posMs):
		tmpDir = tempfile.mkdtemp(prefix="cuNoiseReduce")
		try:
			inPath = os.path.join(tmpDir, "in.wav")
			outPath = os.path.join(tmpDir, "out.wav")
			_writeWavRaw(inPath, dataSnapshot, channels, sampwidth, samplerate)
			nrLevel = NOISE_REDUCTION_NR_LEVELS.get(key, NOISE_REDUCTION_NR_LEVELS["medium"])
			margin = NOISE_REDUCTION_NF_MARGIN_DB.get(key, 0.0)
			floorDb = _estimateNoiseFloorDb(dataSnapshot, channels, sampwidth, samplerate)
			_denoiseWithFfmpeg(ffmpegPath, inPath, outPath, nrLevel, floorDb + margin)
			processed, outChannels, outSampwidth, outFramerate = _readWavRaw(outPath)
			if outChannels != channels or outSampwidth != sampwidth or outFramerate != samplerate:
				# afftdn shouldn't change the format, but if it ever does,
				# don't silently hand back audio that no longer matches
				# what the rest of the dialog thinks it's working with.
				raise Exception("ffmpeg changed the audio format unexpectedly")
			reductionDb = _estimateNoiseReductionDb(dataSnapshot, processed, channels, sampwidth, samplerate)
		except Exception as e:
			log.error("Cloud Uploader: ffmpeg noise reduction failed, falling back to pure Python: %s" % e)
			shutil.rmtree(tmpDir, ignore_errors=True)
			self._reduceNoisePurePythonThread(
				dataSnapshot, channels, sampwidth, samplerate,
				NOISE_REDUCTION_PRESETS.get(key, NOISE_REDUCTION_PRESETS["medium"]), wasPlaying, posMs,
			)
			return
		shutil.rmtree(tmpDir, ignore_errors=True)
		wx.CallAfter(self._noiseReductionDone, processed, reductionDb, wasPlaying, posMs)

	def _reduceNoisePurePythonThread(self, dataSnapshot, channels, sampwidth, samplerate, preset, wasPlaying, posMs):
		try:
			processed, reductionDb = _reduceNoise(dataSnapshot, channels, sampwidth, samplerate, **preset)
		except Exception as e:
			log.error("Cloud Uploader: noise reduction failed: %s" % e)
			wx.CallAfter(self._noiseReductionFailed, str(e), wasPlaying, posMs)
			return
		wx.CallAfter(self._noiseReductionDone, processed, reductionDb, wasPlaying, posMs)

	def _noiseReductionDone(self, processed, reductionDb, wasPlaying, posMs):
		self._micData = processed
		self._invalidateMixBases()
		self._recomputeCurrentData()
		self._writeAllOutputs()
		self._setEditingControlsEnabled(True)
		clipSeconds = self._clipSeconds()
		minutes, seconds = divmod(int(clipSeconds), 60)
		# No separate "no significant background noise" warning - noise
		# reduction is just applied, silently, whenever it doesn't find
		# much to do.
		self.statusCtrl.SetLabel(
			_("Noise reduction applied. Length {m}:{s:02d}").format(m=minutes, s=seconds)
		)
		if reductionDb >= 0.5:
			ui.message(_("Noise reduced by about {db:.0f} dB").format(db=reductionDb))
		self.noiseBtn.SetFocus()
		self._resumePreviewIfNeeded(wasPlaying, posMs)

	def _noiseReductionFailed(self, errorDetail, wasPlaying, posMs):
		self._setEditingControlsEnabled(True)
		if self._undoStack:
			self._undoStack.pop()
			self._refreshUndoRedoButtons()
		gui.messageBox(
			_("Noise reduction failed: {error}").format(error=errorDetail),
			_("Noise reduction failed"),
			wx.OK | wx.ICON_ERROR,
			self,
		)
		self._resumePreviewIfNeeded(wasPlaying, posMs)

	def _setEditingControlsEnabled(self, enabled):
		"""Enables or disables every control that reads or writes the
		current recording, so noise reduction's background thread can't
		race with recording, previewing, or another edit."""
		for ctrl in (
			self.recordBtn, self.previewBtn, self.removeBtn, self.renameBtn,
			self.sensitivityChoice, self.silenceBtn,
			self.noiseSensitivityChoice, self.noiseBtn,
			self.normalizeBtn, self.undoBtn, self.redoBtn,
			self.uploadSaveBtn, self.uploadNoSaveBtn, self.keepBtn,
			self.micVolumeSlider, self.systemVolumeSlider,
		):
			ctrl.Enable(enabled)
		if enabled:
			self._refreshUndoRedoButtons()
			hasMic = self._micData is not None
			hasSys = self._sysData is not None
			hasBoth = hasMic and hasSys
			self.normalizeBtn.Enable(hasMic or hasSys)
			self.sensitivityChoice.Enable(hasMic)
			self.silenceBtn.Enable(hasMic)
			self.noiseSensitivityChoice.Enable(hasMic)
			self.noiseBtn.Enable(hasMic)
			volOk = (self._sourceModeKeys[self.sourceChoice.GetSelection()] == "both") or hasBoth
			self.micVolumeSlider.Enable(volOk and not self._recording)
			self.systemVolumeSlider.Enable(volOk and not self._recording)

	def _pushUndo(self):
		self._undoStack.append(bytearray(self._micData))
		if len(self._undoStack) > 5:
			self._undoStack.pop(0)
		self._redoStack = []
		self._refreshUndoRedoButtons()

	def _refreshUndoRedoButtons(self):
		try:
			self.undoBtn.Enable(bool(self._undoStack))
			self.redoBtn.Enable(bool(self._redoStack))
		except RuntimeError:
			pass

	def onNormalize(self, evt):
		hasMic = self._micData is not None
		hasSys = self._sysData is not None
		if not hasMic and not hasSys:
			return
		micDb = _normalizeGainDb(self._micData, self._micSampwidth) if hasMic else 0.0
		sysDb = _normalizeGainDb(self._sysData, 2) if hasSys else 0.0
		if micDb <= 0.01 and sysDb <= 0.01:
			ui.message(_("Already at maximum volume without clipping"))
			return
		wasPlaying, posMs = self._pausePreviewForEdit()
		if hasMic:
			self._pushUndo()
			if micDb > 0.01:
				self._micData = _applyGainDb(self._micData, self._micSampwidth, micDb)
		if hasSys and sysDb > 0.01:
			self._sysData = _applyGainDb(self._sysData, 2, sysDb)
		self._invalidateMixBases()
		self._recomputeCurrentData()
		self._writeAllOutputs()
		self._volumeDirty = False
		if hasMic and hasSys:
			ui.message(_("Microphone and computer audio volume normalized"))
		else:
			ui.message(_("Volume normalized"))
		self.normalizeBtn.SetFocus()
		self._resumePreviewIfNeeded(wasPlaying, posMs)

	def onUndo(self, evt):
		if not self._undoStack:
			ui.message(_("Nothing to undo"))
			return
		wasPlaying, posMs = self._pausePreviewForEdit()
		self._redoStack.append(bytearray(self._micData))
		self._micData = self._undoStack.pop()
		self._invalidateMixBases()
		self._recomputeCurrentData()
		self._writeAllOutputs()
		self._refreshUndoRedoButtons()
		clipSeconds = self._clipSeconds()
		minutes, seconds = divmod(int(clipSeconds), 60)
		self.statusCtrl.SetLabel(_("Undone. Length {m}:{s:02d}").format(m=minutes, s=seconds))
		ui.message(_("Undone"))
		self.undoBtn.SetFocus()
		self._resumePreviewIfNeeded(wasPlaying, posMs)

	def onRedo(self, evt):
		if not self._redoStack:
			ui.message(_("Nothing to redo"))
			return
		wasPlaying, posMs = self._pausePreviewForEdit()
		self._undoStack.append(bytearray(self._micData))
		self._micData = self._redoStack.pop()
		self._invalidateMixBases()
		self._recomputeCurrentData()
		self._writeAllOutputs()
		self._refreshUndoRedoButtons()
		clipSeconds = self._clipSeconds()
		minutes, seconds = divmod(int(clipSeconds), 60)
		self.statusCtrl.SetLabel(_("Redone. Length {m}:{s:02d}").format(m=minutes, s=seconds))
		ui.message(_("Redone"))
		self.redoBtn.SetFocus()
		self._resumePreviewIfNeeded(wasPlaying, posMs)

	def onMicVolumeDragging(self, evt):
		self._micGainDb = float(self.micVolumeSlider.GetValue())
		self._volumeDirty = True
		if self._playing:
			self._previewPlayer.setGains(self._micGainDb, self._sysGainDb)
		else:
			self._pendingVolumeAnnounce = ("mic", self._micGainDb)
			self._volumeApplyTimer.Start(300, oneShot=True)
		evt.Skip()

	def onSystemVolumeDragging(self, evt):
		self._sysGainDb = float(self.systemVolumeSlider.GetValue())
		self._volumeDirty = True
		if self._playing:
			self._previewPlayer.setGains(self._micGainDb, self._sysGainDb)
		else:
			self._pendingVolumeAnnounce = ("sys", self._sysGainDb)
			self._volumeApplyTimer.Start(300, oneShot=True)
		evt.Skip()

	def onMicVolumeChanged(self, evt):
		self._micGainDb = float(self.micVolumeSlider.GetValue())
		self._volumeDirty = True
		ui.message(_("Microphone volume {db:+.0f} dB").format(db=self._micGainDb))
		if self._playing:
			self._previewPlayer.setGains(self._micGainDb, self._sysGainDb)
		evt.Skip()

	def onSystemVolumeChanged(self, evt):
		self._sysGainDb = float(self.systemVolumeSlider.GetValue())
		self._volumeDirty = True
		ui.message(_("Computer audio volume {db:+.0f} dB").format(db=self._sysGainDb))
		if self._playing:
			self._previewPlayer.setGains(self._micGainDb, self._sysGainDb)
		evt.Skip()

	def _onVolumeApplyTimer(self, evt):
		pending = self._pendingVolumeAnnounce
		self._pendingVolumeAnnounce = None
		if pending is None:
			return
		which, value = pending
		if which == "mic":
			ui.message(_("Microphone volume {db:+.0f} dB").format(db=value))
		else:
			ui.message(_("Computer audio volume {db:+.0f} dB").format(db=value))

	def _mixWithCurrentGains(self):
		"""Returns mixed PCM using current volume gains without writing disk."""
		if self._micMixBase is not None and self._sysMixBase is not None:
			micGained = _applyGainDb(self._micMixBase, 2, self._micGainDb)
			sysGained = _applyGainDb(self._sysMixBase, 2, self._sysGainDb)
			return _mixStereoTracks(micGained, sysGained), 2, self._mixSampleRate or 48000
		self._recomputeCurrentData()
		return self._currentData, self._currentChannels, self._mixSampleRate

	def _flushVolumeIfDirty(self):
		"""Bakes current per-track volume gains into the permanent export
		file(s). Called only when uploading or keeping the recording."""
		if not self._hasRecording or not getattr(self, "_volumeDirty", False):
			return
		data, channels, rate = self._mixWithCurrentGains()
		self._currentData = data
		self._currentChannels = channels
		self._mixSampleRate = rate
		self._writeAllOutputs()
		self._volumeDirty = False
		_removeIfExists(self._previewPath)

	def onRemoveRecording(self, evt):
		self._stopPreview()
		if not self._hasRecording:
			return
		if gui.messageBox(
			_("Delete this recording from your device? This cannot be undone."),
			_("Remove recording"),
			wx.YES | wx.NO | wx.ICON_WARNING,
			self,
		) != wx.YES:
			return
		for path in (self._outputPath, self._previewPath, self._micOutputPath, self._sysOutputPath):
			try:
				if os.path.exists(path):
					os.remove(path)
			except Exception as e:
				log.error("Cloud Uploader: could not remove recording: %s" % e)
		self._hasRecording = False
		self._micData = None
		self._sysData = None
		self._currentData = None
		self._invalidateMixBases()
		self._undoStack = []
		self._redoStack = []
		try:
			self._micGainDb = float(config.conf["cloudUploader"]["micGainDb"])
		except Exception:
			self._micGainDb = 0.0
		try:
			self._sysGainDb = float(config.conf["cloudUploader"]["systemGainDb"])
		except Exception:
			self._sysGainDb = 0.0
		self.micVolumeSlider.SetValue(int(round(self._micGainDb)))
		self.systemVolumeSlider.SetValue(int(round(self._sysGainDb)))
		self.previewBtn.Disable()
		self.normalizeBtn.Disable()
		self.undoBtn.Disable()
		self.redoBtn.Disable()
		self.sensitivityChoice.Disable()
		self.silenceBtn.Disable()
		self.noiseSensitivityChoice.Disable()
		self.noiseBtn.Disable()
		self.micVolumeSlider.Disable()
		self.systemVolumeSlider.Disable()
		self.uploadSaveBtn.Disable()
		self.uploadNoSaveBtn.Disable()
		self.keepBtn.Disable()
		self.removeBtn.Disable()
		self.renameBtn.Disable()
		self.recordBtn.SetLabel(_("&Record"))
		self._updateSourceControls()  # unlock source/device pickers again
		self.statusCtrl.SetLabel(_("Recording removed. Press Record to begin."))
		ui.message(_("Recording removed"))
		self.recordBtn.SetFocus()

	def onRenameRecording(self, evt):
		if not self._hasRecording:
			return
		self._stopPreview()
		currentName = os.path.splitext(os.path.basename(self._outputPath))[0]
		dlg = wx.TextEntryDialog(self, _("Enter a new name for this recording:"), _("Rename recording"), currentName)
		try:
			if dlg.ShowModal() != wx.ID_OK:
				return
			newName = dlg.GetValue().strip()
		finally:
			dlg.Destroy()
		if not newName:
			return
		for ch in '<>:"/\\|?*':
			newName = newName.replace(ch, "_")
		renamePlan = []
		for attr, suffix in (("_outputPath", ""), ("_micOutputPath", "_mic"), ("_sysOutputPath", "_system")):
			oldPath = getattr(self, attr)
			ext = os.path.splitext(oldPath)[1]
			newPath = os.path.join(_getRecordingsFolder(), newName + suffix + ext)
			if os.path.normcase(newPath) != os.path.normcase(oldPath) and os.path.exists(newPath):
				ui.message(_("A recording with that name already exists"))
				return
			renamePlan.append((attr, oldPath, newPath))
		try:
			for attr, oldPath, newPath in renamePlan:
				if os.path.exists(oldPath):
					os.rename(oldPath, newPath)
		except Exception as e:
			log.error("Cloud Uploader: could not rename recording: %s" % e)
			gui.messageBox(
				_("Could not rename the recording: {error}").format(error=e),
				_("Rename recording"),
				wx.OK | wx.ICON_ERROR,
				self,
			)
			return
		for attr, oldPath, newPath in renamePlan:
			setattr(self, attr, newPath)
		ui.message(_("Recording renamed to {name}").format(name=newName))
		self.renameBtn.SetFocus()

	def _onTimer(self, evt):
		if self._micRecorder is not None:
			self._micRecorder.poll()
		if self._sysRecorder is not None:
			self._sysRecorder.poll()
		elapsed = int(time.time() - self._startTime)
		minutes, seconds = divmod(elapsed, 60)
		self.statusCtrl.SetLabel(_("Recording... {m}:{s:02d}").format(m=minutes, s=seconds))

	def onPreviewToggle(self, evt):
		if self._playing:
			self._stopPreview()
			return
		if not self._hasRecording:
			return
		try:
			self._startStreamingPreview(startMs=0)
		except Exception as e:
			log.error("Cloud Uploader: could not play preview: %s" % e)
			ui.message(_("Could not play preview"))
			return
		self.previewBtn.SetLabel(_("&Stop preview"))
		ui.message(_("Playing preview"))

	def _startStreamingPreview(self, startMs=0):
		single = None
		singleChannels = 2
		micBase = self._micMixBase
		sysBase = self._sysMixBase
		if micBase is None or sysBase is None:
			# Single-source (or bases not ready): play the mixed PCM.
			single = self._currentData
			singleChannels = self._currentChannels or 2
			micBase = None
			sysBase = None
		self._previewPlayer.start(
			micBase, sysBase, single,
			self._mixSampleRate or 44100,
			self._micGainDb, self._sysGainDb,
			startMs=startMs,
			singleChannels=singleChannels,
		)
		self._playing = True
		self._previewLengthMs = self._previewPlayer.lengthMs
		self._previewTimer.Start(30)

	def _onPreviewTimer(self, evt):
		if not self._playing:
			return
		self._previewPlayer.poll()
		if not self._previewPlayer.isPlaying:
			self._stopPreview()

	def _stopPreview(self):
		if not self._playing and not self._previewPlayer.isPlaying:
			return
		self._previewTimer.Stop()
		try:
			self._previewPlayer.stop()
		except Exception:
			pass
		self._playing = False
		try:
			self.previewBtn.SetLabel(_("&Preview"))
		except RuntimeError:
			pass

	def _pausePreviewForEdit(self):
		if not self._playing:
			return False, 0
		posMs = self._previewPlayer.positionMs
		self._stopPreview()
		return True, posMs

	def _resumePreviewIfNeeded(self, wasPlaying, posMs):
		if not wasPlaying:
			return
		if not self._hasRecording:
			return
		try:
			self._startStreamingPreview(startMs=posMs)
			self.previewBtn.SetLabel(_("&Stop preview"))
		except Exception as e:
			log.error("Cloud Uploader: could not resume preview: %s" % e)
			try:
				self.previewBtn.SetLabel(_("&Preview"))
			except RuntimeError:
				pass

	def onUploadAndSave(self, evt):
		self._finish(RESULT_UPLOAD_SAVE)

	def onUploadWithoutSaving(self, evt):
		self._finish(RESULT_UPLOAD_NO_SAVE)

	def onKeepWithoutUploading(self, evt):
		self._finish(RESULT_KEEP_NO_UPLOAD)

	def _finish(self, resultCode):
		if self._recording:
			self._stopRecording()
		self._stopPreview()
		if not self._hasRecording:
			ui.message(_("Please record something first"))
			return
		try:
			self._flushVolumeIfDirty()
		except Exception as e:
			log.error("Cloud Uploader: could not apply volume before finishing: %s" % e)
		self.EndModal(resultCode)

	def onCancel(self, evt):
		if self._recording:
			self._timer.Stop()
			for recorder in (self._micRecorder, self._sysRecorder):
				if recorder is not None:
					try:
						recorder.abort()
					except Exception:
						pass
			self._excludeNVDAActive = False
		self._stopPreview()
		self.EndModal(wx.ID_CANCEL)
		if hasattr(evt, "Veto"):
			evt.Veto()

	def GetOutputPaths(self):
		"""Returns the list of file(s) this recording should be uploaded
		or kept as: one combined file normally, or a microphone file plus
		a computer-audio file when both were recorded and separate
		tracks were requested."""
		if self._sourceMode == "both" and self.separateTracksCheckbox.GetValue():
			return [self._micOutputPath, self._sysOutputPath]
		return [self._outputPath]



def _addSectionHeader(helper, parent, text):
	header = wx.StaticText(parent, label=text)
	font = header.GetFont()
	font = font.Bold()
	header.SetFont(font)
	helper.addItem(header)


class DebugLogDialog(wx.Dialog):
	"""Shows Cloud Uploader's own recent log lines - a rolling record kept
	separately from NVDA's full log, so there's no need to dig through
	everything else NVDA logs just to find the relevant bit."""

	def __init__(self, parent):
		super().__init__(parent, title=_("Cloud Uploader debug log"))
		mainSizer = wx.BoxSizer(wx.VERTICAL)
		helper = gui.guiHelper.BoxSizerHelper(self, sizer=mainSizer)

		self.logText = helper.addItem(
			wx.TextCtrl(
				self,
				value=self._currentLogText(),
				style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_DONTWRAP,
				size=(600, 350),
			)
		)
		self.logText.SetFocus()

		buttonHelper = gui.guiHelper.ButtonHelper(wx.HORIZONTAL)
		self.copyButton = buttonHelper.addButton(self, label=_("&Copy to clipboard"))
		self.copyButton.Bind(wx.EVT_BUTTON, self.onCopy)
		self.clearButton = buttonHelper.addButton(self, label=_("C&lear log"))
		self.clearButton.Bind(wx.EVT_BUTTON, self.onClear)
		self.closeButton = buttonHelper.addButton(self, label=_("Clos&e"))
		self.closeButton.Bind(wx.EVT_BUTTON, lambda evt: self.EndModal(wx.ID_CLOSE))
		helper.addItem(buttonHelper)

		self.SetEscapeId(wx.ID_CLOSE)
		mainSizer.Fit(self)
		self.Sizer = mainSizer
		self.CentreOnScreen()

	def _currentLogText(self):
		if not _debugLogBuffer:
			return _("No Cloud Uploader log entries yet this session.")
		return "\n".join(_debugLogBuffer)

	def onCopy(self, evt):
		api.copyToClip(self.logText.GetValue(), notify=True)

	def onClear(self, evt):
		_debugLogBuffer.clear()
		self.logText.SetValue(self._currentLogText())
		ui.message(_("Debug log cleared"))


class CloudUploaderSettingsPanel(gui.settingsDialogs.SettingsPanel):
	title = _("Cloud Uploader")

	def makeSettings(self, settingsSizer):
		helper = gui.guiHelper.BoxSizerHelper(self, sizer=settingsSizer)

		# --- Uploading ---
		_addSectionHeader(helper, self, _("Uploading"))

		self._hostKeys = ["ask"] + [host.key for host in ALL_HOSTS]
		hostLabels = [_("Always ask")] + [host.label for host in ALL_HOSTS]
		self.hostChoice = helper.addLabeledControl(_("Default upload host:"), wx.Choice, choices=hostLabels)
		currentHostKey = config.conf["cloudUploader"]["defaultHost"]
		try:
			hostIndex = self._hostKeys.index(currentHostKey)
		except ValueError:
			hostIndex = 0
		self.hostChoice.SetSelection(hostIndex)

		self.autoCopyCheckbox = helper.addItem(
			wx.CheckBox(self, label=_("Automatically copy the link and skip the confirmation dialog"))
		)
		self.autoCopyCheckbox.SetValue(config.conf["cloudUploader"]["autoCopyOnComplete"])

		self.onlyWorkingCheckbox = helper.addItem(
			wx.CheckBox(self, label=_("After checking which hosts are up, show only the hosts that are working"))
		)
		self.onlyWorkingCheckbox.SetValue(config.conf["cloudUploader"]["showOnlyWorkingHosts"])

		self.maxHistoryCtrl = helper.addLabeledControl(
			_("Maximum number of links to keep in history:"),
			wx.SpinCtrl,
			min=1,
			max=200,
		)
		self.maxHistoryCtrl.SetValue(config.conf["cloudUploader"]["maxHistoryEntries"])

		self.dropboxStatusLabel = wx.StaticText(self, label=_dropboxStatusText())
		self.dropboxStatusLabel.Wrap(380)
		helper.addItem(self.dropboxStatusLabel)

		disconnectDropboxBtn = wx.Button(self, label=_("Disconnect Dropbox"))
		disconnectDropboxBtn.Bind(wx.EVT_BUTTON, self.onDisconnectDropbox)
		helper.addItem(disconnectDropboxBtn)

		# --- YouTube downloads ---
		_addSectionHeader(helper, self, _("YouTube downloads"))

		self.ytVersionLabel = wx.StaticText(self, label=self._ytVersionText())
		helper.addItem(self.ytVersionLabel)

		ytUpdateBtn = wx.Button(self, label=_("&Check for yt-dlp updates"))
		ytUpdateBtn.Bind(wx.EVT_BUTTON, self.onCheckYtDlpUpdates)
		helper.addItem(ytUpdateBtn)

		if _isWindows7():
			self.quickJsVersionLabel = wx.StaticText(self, label=self._quickJsVersionText())
			helper.addItem(self.quickJsVersionLabel)

			quickJsDownloadBtn = wx.Button(self, label=_("Download &QuickJS"))
			quickJsDownloadBtn.Bind(wx.EVT_BUTTON, self.onDownloadQuickJs)
			helper.addItem(quickJsDownloadBtn)

		self.convertYouTubeCheckbox = helper.addItem(
			wx.CheckBox(self, label=_("Convert YouTube audio to MP3"))
		)
		self.convertYouTubeCheckbox.SetValue(config.conf["cloudUploader"]["convertYouTubeToMp3"])
		_convertNote = wx.StaticText(
			self,
			label=_(
				"Conversion needs ffmpeg. Without ffmpeg, the audio downloads in its original "
				"format (usually Opus) and is uploaded that way, even when this box is checked."
			),
		)
		_convertNote.Wrap(380)
		helper.addItem(_convertNote)

		self.keepYouTubeCheckbox = helper.addItem(
			wx.CheckBox(self, label=_("Keep the downloaded YouTube audio after uploading"))
		)
		self.keepYouTubeCheckbox.SetValue(config.conf["cloudUploader"]["keepYouTubeDownload"])

		# --- Voice recording ---
		_addSectionHeader(helper, self, _("Voice recording"))

		self._formatKeys = [key for key, ext, label in RECORDING_FORMATS]
		formatLabels = [label for key, ext, label in RECORDING_FORMATS]
		self.formatChoice = helper.addLabeledControl(_("Record in format:"), wx.Choice, choices=formatLabels)
		try:
			formatIndex = self._formatKeys.index(config.conf["cloudUploader"]["recordingFormat"])
		except ValueError:
			formatIndex = 0
		self.formatChoice.SetSelection(formatIndex)

		self._qualityKeys = [key for key, label, bitrate, rate, comp in AUDIO_QUALITY_LEVELS]
		qualityLabels = [label for key, label, bitrate, rate, comp in AUDIO_QUALITY_LEVELS]
		self.qualityChoice = helper.addLabeledControl(
			_("Audio quality (applies to MP3 and FLAC):"), wx.Choice, choices=qualityLabels
		)
		try:
			qualityIndex = self._qualityKeys.index(config.conf["cloudUploader"]["audioQuality"])
		except ValueError:
			qualityIndex = len(self._qualityKeys) - 1
		self.qualityChoice.SetSelection(qualityIndex)

		self._micDevices = _listInputDevices()
		micLabels = [name for _id, name in self._micDevices]
		self.micDeviceChoice = helper.addLabeledControl(_("Recording device:"), wx.Choice, choices=micLabels)
		configuredMicId = config.conf["cloudUploader"]["micDeviceId"]
		micIndex = 0
		for i, (devId, _name) in enumerate(self._micDevices):
			if devId == configuredMicId:
				micIndex = i
				break
		self.micDeviceChoice.SetSelection(micIndex)

		self._systemDevices = _listOutputDevices()
		systemLabels = [name for _id, name in self._systemDevices]
		self.systemDeviceChoice = helper.addLabeledControl(
			_("Computer audio comes from:"), wx.Choice, choices=systemLabels
		)
		configuredSystemId = config.conf["cloudUploader"]["systemDeviceId"] or None
		systemIndex = 0
		for i, (devId, _name) in enumerate(self._systemDevices):
			if devId == configuredSystemId:
				systemIndex = i
				break
		self.systemDeviceChoice.SetSelection(systemIndex)

		self._channelModeKeys = ["stereo", "mono"]
		channelModeLabels = [_("Stereo (if the device supports it)"), _("Mono")]
		self.channelModeChoice = helper.addLabeledControl(
			_("Recording channels:"), wx.Choice, choices=channelModeLabels
		)
		channelModeIndex = 1 if config.conf["cloudUploader"]["micPreferMono"] else 0
		self.channelModeChoice.SetSelection(channelModeIndex)

		self._sourceModeKeys = [key for key, label in RECORD_SOURCE_MODES]
		sourceModeLabels = [label for key, label in RECORD_SOURCE_MODES]
		self.sourceModeChoice = helper.addLabeledControl(
			_("Default what to record:"), wx.Choice, choices=sourceModeLabels
		)
		try:
			sourceModeIndex = self._sourceModeKeys.index(config.conf["cloudUploader"]["recordSourceMode"])
		except ValueError:
			sourceModeIndex = 0
		self.sourceModeChoice.SetSelection(sourceModeIndex)

		self.separateTracksCheckbox = helper.addItem(
			wx.CheckBox(
				self,
				label=_("When recording both microphone and computer audio, save them as separate tracks by default"),
			)
		)
		self.separateTracksCheckbox.SetValue(config.conf["cloudUploader"]["saveSeparateTracks"])

		self.excludeNVDACheckbox = helper.addItem(
			wx.CheckBox(
				self,
				label=_(
					"Exclude NVDA from computer audio by default "
					"(keeps NVDA speaking; recording omits NVDA audio)"
				),
			)
		)
		self.excludeNVDACheckbox.SetValue(config.conf["cloudUploader"]["excludeNVDAAudio"])

		try:
			defaultMicGain = int(round(float(config.conf["cloudUploader"]["micGainDb"])))
		except Exception:
			defaultMicGain = 0
		try:
			defaultSysGain = int(round(float(config.conf["cloudUploader"]["systemGainDb"])))
		except Exception:
			defaultSysGain = 0
		self.micGainSlider = helper.addLabeledControl(
			_("Default microphone volume when recording both (dB):"),
			wx.Slider,
			minValue=-20,
			maxValue=20,
			value=defaultMicGain,
			style=wx.SL_HORIZONTAL | wx.SL_AUTOTICKS,
		)
		self.systemGainSlider = helper.addLabeledControl(
			_("Default computer audio volume when recording both (dB):"),
			wx.Slider,
			minValue=-20,
			maxValue=20,
			value=defaultSysGain,
			style=wx.SL_HORIZONTAL | wx.SL_AUTOTICKS,
		)

		self.ffmpegPathCtrl = helper.addLabeledControl(
			_("Path to ffmpeg.exe, used to encode voice recordings to MP3/FLAC (leave blank to auto-detect from PATH):"),
			wx.TextCtrl,
		)
		self.ffmpegPathCtrl.SetValue(config.conf["cloudUploader"]["ffmpegPath"])

		self.ffmpegVersionLabel = wx.StaticText(self, label=self._ffmpegVersionText())
		helper.addItem(self.ffmpegVersionLabel)

		ffmpegDownloadBtn = wx.Button(self, label=_("Download &ffmpeg"))
		ffmpegDownloadBtn.Bind(wx.EVT_BUTTON, self.onDownloadFfmpeg)
		helper.addItem(ffmpegDownloadBtn)

		self.autoStartRecordingCheckbox = helper.addItem(
			wx.CheckBox(
				self,
				label=_(
					"Start recording immediately when choosing \"Record a new voice clip\" "
					"(uses your default source, devices, and volumes; press Stop when finished)"
				),
			)
		)
		self.autoStartRecordingCheckbox.SetValue(config.conf["cloudUploader"]["autoStartRecording"])

		# --- NVDA+alt+o menu ---
		_addSectionHeader(helper, self, _("NVDA+alt+o menu"))

		self.showRecordInMenuCheckbox = helper.addItem(
			wx.CheckBox(self, label=_("Show \"Record\" in the NVDA+alt+o menu"))
		)
		self.showRecordInMenuCheckbox.SetValue(config.conf["cloudUploader"]["showRecordInMenu"])

		self.showBackgroundInMenuCheckbox = helper.addItem(
			wx.CheckBox(self, label=_("Show \"Background recording\" in the NVDA+alt+o menu"))
		)
		self.showBackgroundInMenuCheckbox.SetValue(config.conf["cloudUploader"]["showBackgroundInMenu"])

		self.showHistoryInMenuCheckbox = helper.addItem(
			wx.CheckBox(self, label=_("Show \"History\" in the NVDA+alt+o menu"))
		)
		self.showHistoryInMenuCheckbox.SetValue(config.conf["cloudUploader"]["showHistoryInMenu"])

		# --- Recordings stored on this device ---
		_addSectionHeader(helper, self, _("Recordings stored on this device"))

		recordingsBtnSizer = wx.BoxSizer(wx.HORIZONTAL)
		openFolderBtn = wx.Button(self, label=_("&Open recordings folder"))
		openFolderBtn.Bind(wx.EVT_BUTTON, self.onOpenRecordingsFolder)
		recordingsBtnSizer.Add(openFolderBtn, flag=wx.RIGHT, border=10)
		clearRecordingsBtn = wx.Button(self, label=_("&Clear all recordings"))
		clearRecordingsBtn.Bind(wx.EVT_BUTTON, self.onClearRecordings)
		recordingsBtnSizer.Add(clearRecordingsBtn)
		helper.addItem(recordingsBtnSizer)

		# --- Other ---
		_addSectionHeader(helper, self, _("Other"))

		donateBtn = wx.Button(self, label=_("&Donate to support development"))
		donateBtn.Bind(wx.EVT_BUTTON, self.onDonate)
		helper.addItem(donateBtn)

		debugLogBtn = wx.Button(self, label=_("&View debug log"))
		debugLogBtn.Bind(wx.EVT_BUTTON, self.onViewDebugLog)
		helper.addItem(debugLogBtn)

	def onDisconnectDropbox(self, evt):
		if not _getDropboxRefreshToken():
			ui.message(_("Dropbox is not connected."))
			return
		_storeDropboxRefreshToken("")
		try:
			self.dropboxStatusLabel.SetLabel(_dropboxStatusText())
		except Exception:
			pass
		ui.message(_("Dropbox disconnected. Cloud Uploader will ask you to sign in again next time you upload to Dropbox."))

	def onViewDebugLog(self, evt):
		dlg = DebugLogDialog(self)
		dlg.ShowModal()
		dlg.Destroy()

	def onDonate(self, evt):
		webbrowser.open("https://ko-fi.com/naday")

	def _ffmpegVersionText(self):
		# The panel never runs ffmpeg itself: it only shows the last
		# version checked during this session, if any.
		if "ffmpeg" not in _VERSION_CACHE:
			return _("ffmpeg version: checked when needed")
		version = _VERSION_CACHE["ffmpeg"]
		if version:
			return _("ffmpeg version: {version}").format(version=version)
		return _(
			"ffmpeg is not installed yet. It is needed to encode voice recordings to MP3 or FLAC "
			"and to convert YouTube audio to MP3."
		)

	def onDownloadFfmpeg(self, evt):
		# Pressing this button is itself consent to download ffmpeg.
		def onSuccess(path):
			try:
				config.conf["cloudUploader"]["ffmpegPath"] = path
				config.conf.save()
			except Exception:
				pass
			try:
				self.ffmpegPathCtrl.SetValue(path)
			except Exception:
				pass
			try:
				# Run the check once now that ffmpeg was just downloaded,
				# so the label below shows the real version.
				_getInstalledFfmpegVersion()
				self.ffmpegVersionLabel.SetLabel(self._ffmpegVersionText())
			except Exception:
				pass
			ui.message(_("ffmpeg downloaded and ready to use."))

		def onFailure(error):
			if error:
				ui.message(_("Could not download ffmpeg: {error}").format(error=error))
			else:
				ui.message(_("ffmpeg download cancelled"))

		if not startFfmpegDownload(self, onSuccess, onFailure):
			ui.message(_("An ffmpeg download is already in progress"))

	def _quickJsVersionText(self):
		# The panel never runs QuickJS itself: it only shows the last
		# version checked during this session, if any.
		if "quickjs" not in _VERSION_CACHE:
			return _("QuickJS version: checked when needed")
		version = _VERSION_CACHE["quickjs"]
		if version:
			return _("QuickJS version: {version}").format(version=version)
		return _(
			"QuickJS is not installed yet. It is needed for YouTube downloads on Windows 7."
		)

	def onDownloadQuickJs(self, evt):
		# Pressing this button is itself consent to set up QuickJS.
		def onSuccess(path):
			try:
				self.quickJsVersionLabel.SetLabel(self._quickJsVersionText())
			except Exception:
				pass
			ui.message(_("QuickJS is ready to use."))

		def onFailure(error):
			if error:
				ui.message(_("Could not set up QuickJS: {error}").format(error=error))
			else:
				ui.message(_("QuickJS setup cancelled"))

		if not startQuickJsDownload(self, onSuccess, onFailure):
			ui.message(_("A QuickJS setup is already in progress"))

	def _ytVersionText(self):
		# The panel never runs yt-dlp itself: it only shows the last
		# version checked during this session, if any.
		if "ytdlp" not in _VERSION_CACHE:
			return _("yt-dlp version: checked when needed")
		version = _VERSION_CACHE["ytdlp"]
		if version:
			text = _("yt-dlp version: {version}").format(version=version)
			if _isWindows7():
				text += " " + _("(newest version for Windows 7)")
			return text
		return _("yt-dlp is not installed yet. It will be downloaded the first time you paste a YouTube link.")

	def onCheckYtDlpUpdates(self, evt):
		# Pressing this button is itself consent to download yt-dlp if it
		# is missing, or to replace it with a newer version.
		threading.Thread(target=self._checkYtDlpUpdatesThread, daemon=True).start()
		ui.message(_("Checking for yt-dlp updates, please wait..."))

	def _checkYtDlpUpdatesThread(self):
		try:
			installed = _getInstalledYtDlpVersion()
			latest = _getLatestYtDlpVersion()
			if latest is None:
				wx.CallAfter(
					ui.message,
					_("Could not check for yt-dlp updates. Check your internet connection and try again."),
				)
				return
			installedParsed = _parseYtDlpVersion(installed)
			latestParsed = _parseYtDlpVersion(latest)
			if (
				installed is not None
				and installedParsed is not None
				and latestParsed is not None
				and installedParsed >= latestParsed
			):
				if _isWindows7():
					message = _(
						"yt-dlp is up to date (version {version}, the newest version that supports Windows 7)."
					).format(version=installed)
				else:
					message = _("yt-dlp is up to date (version {version}).").format(version=installed)
				wx.CallAfter(ui.message, message)
				return
			# A newer version is available, or nothing is installed yet.
			_downloadedPath, usedFallback = _downloadYtDlpExe(None, None)
			newVersion = _getInstalledYtDlpVersion() or latest
			wx.CallAfter(self._onYtDlpUpdated, newVersion, usedFallback)
		except Exception as e:
			log.error("Cloud Uploader: yt-dlp update check failed: %s" % e)
			wx.CallAfter(ui.message, _("Could not update yt-dlp: {error}").format(error=e))

	def _onYtDlpUpdated(self, version, usedFallback=False):
		try:
			self.ytVersionLabel.SetLabel(self._ytVersionText())
		except Exception:
			pass
		if usedFallback:
			ui.message(
				_(
					"yt-dlp updated to version {version}. The Windows 7 build could "
					"not be downloaded, so the older official version was installed "
					"instead. It may not work with current YouTube."
				).format(version=version)
			)
		else:
			ui.message(_("yt-dlp updated to version {version}.").format(version=version))

	def onOpenRecordingsFolder(self, evt):
		try:
			_openRecordingsFolder()
		except Exception as e:
			log.error("Cloud Uploader: could not open recordings folder: %s" % e)
			gui.messageBox(
				_("Could not open the recordings folder: {error}").format(error=e),
				_("Error"),
				wx.OK | wx.ICON_ERROR,
				self,
			)

	def onClearRecordings(self, evt):
		folder = _getRecordingsFolder()
		if gui.messageBox(
			_("Remove all recordings stored on this device? This cannot be undone."),
			_("Clear all recordings"),
			wx.YES | wx.NO | wx.ICON_WARNING,
			self,
		) != wx.YES:
			return
		removed = 0
		try:
			names = os.listdir(folder)
		except Exception:
			names = []
		for name in names:
			path = os.path.join(folder, name)
			try:
				os.remove(path)
				removed += 1
			except Exception:
				pass
		gui.messageBox(
			_("Removed {n} recording(s).").format(n=removed),
			_("Clear all recordings"),
			wx.OK,
			self,
		)

	def onSave(self):
		config.conf["cloudUploader"]["defaultHost"] = self._hostKeys[self.hostChoice.GetSelection()]
		config.conf["cloudUploader"]["autoCopyOnComplete"] = self.autoCopyCheckbox.GetValue()
		config.conf["cloudUploader"]["maxHistoryEntries"] = self.maxHistoryCtrl.GetValue()
		config.conf["cloudUploader"]["showOnlyWorkingHosts"] = self.onlyWorkingCheckbox.GetValue()
		config.conf["cloudUploader"]["recordingFormat"] = self._formatKeys[self.formatChoice.GetSelection()]
		config.conf["cloudUploader"]["audioQuality"] = self._qualityKeys[self.qualityChoice.GetSelection()]
		config.conf["cloudUploader"]["convertYouTubeToMp3"] = self.convertYouTubeCheckbox.GetValue()
		config.conf["cloudUploader"]["keepYouTubeDownload"] = self.keepYouTubeCheckbox.GetValue()
		config.conf["cloudUploader"]["ffmpegPath"] = self.ffmpegPathCtrl.GetValue()
		config.conf["cloudUploader"]["micDeviceId"] = self._micDevices[self.micDeviceChoice.GetSelection()][0]
		config.conf["cloudUploader"]["systemDeviceId"] = self._systemDevices[self.systemDeviceChoice.GetSelection()][0] or ""
		config.conf["cloudUploader"]["micPreferMono"] = self.channelModeChoice.GetSelection() == 1
		config.conf["cloudUploader"]["recordSourceMode"] = self._sourceModeKeys[self.sourceModeChoice.GetSelection()]
		config.conf["cloudUploader"]["saveSeparateTracks"] = self.separateTracksCheckbox.GetValue()
		config.conf["cloudUploader"]["excludeNVDAAudio"] = self.excludeNVDACheckbox.GetValue()
		config.conf["cloudUploader"]["micGainDb"] = float(self.micGainSlider.GetValue())
		config.conf["cloudUploader"]["systemGainDb"] = float(self.systemGainSlider.GetValue())
		config.conf["cloudUploader"]["autoStartRecording"] = self.autoStartRecordingCheckbox.GetValue()
		config.conf["cloudUploader"]["showRecordInMenu"] = self.showRecordInMenuCheckbox.GetValue()
		config.conf["cloudUploader"]["showBackgroundInMenu"] = self.showBackgroundInMenuCheckbox.GetValue()
		config.conf["cloudUploader"]["showHistoryInMenu"] = self.showHistoryInMenuCheckbox.GetValue()


class TermsDialog(wx.Dialog):
	"""One-time (per terms version) notice about third-party upload hosts.

	Requires the person to check an "I understand" box before Agree becomes
	available. Disagreeing, or dismissing with Escape, closes the dialog
	without recording acceptance, so it is shown again on the next NVDA
	startup.
	"""

	def __init__(self, parent, termsVersion):
		super().__init__(
			parent,
			title=_("Cloud Uploader: upload hosts and terms of service"),
		)
		self._termsVersion = termsVersion
		mainSizer = wx.BoxSizer(wx.VERTICAL)
		helper = gui.guiHelper.BoxSizerHelper(self, sizer=mainSizer)

		text = helper.addItem(
			wx.TextCtrl(
				self,
				value=TERMS_TEXT,
				style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_BESTWRAP,
				size=(500, 250),
			)
		)
		text.SetFocus()

		self.understandCheckbox = helper.addItem(
			wx.CheckBox(
				self,
				label=_("I have read and understand the above"),
			)
		)
		self.understandCheckbox.Bind(wx.EVT_CHECKBOX, self.onCheckboxToggled)

		buttonHelper = gui.guiHelper.ButtonHelper(wx.HORIZONTAL)
		self.agreeButton = buttonHelper.addButton(self, label=_("&Agree"))
		self.agreeButton.Bind(wx.EVT_BUTTON, self.onAgree)
		self.agreeButton.Disable()
		self.disagreeButton = buttonHelper.addButton(self, label=_("&Disagree"))
		self.disagreeButton.Bind(wx.EVT_BUTTON, self.onDisagree)
		helper.addDialogDismissButtons(buttonHelper)

		self.Bind(wx.EVT_CLOSE, self.onClose)

		mainSizer.Fit(self)
		self.Sizer = mainSizer
		self.CentreOnScreen()

	def onCheckboxToggled(self, evt):
		self.agreeButton.Enable(self.understandCheckbox.GetValue())

	def onAgree(self, evt):
		if not self.understandCheckbox.GetValue():
			return
		config.conf["cloudUploader"]["termsAcceptedVersion"] = self._termsVersion
		try:
			config.conf.save()
		except Exception:
			log.error("Cloud Uploader: could not save terms acceptance", exc_info=True)
		self.EndModal(wx.ID_OK)

	def onDisagree(self, evt):
		# Do not record acceptance; the dialog will be shown again next startup.
		self.EndModal(wx.ID_CANCEL)

	def onClose(self, evt):
		# Escape / window close: same as Disagree, do not record acceptance.
		self.EndModal(wx.ID_CANCEL)


def _getCopiedFilesFromClipboard():
	"""Returns the paths of files copied in Explorer (CF_HDROP), or
	an empty list when the clipboard holds no files or cannot be
	read. Only file references are read, never clipboard text, so
	this never picks up a YouTube link on its own."""
	try:
		if not wx.TheClipboard.Open():
			return []
		try:
			data = wx.FileDataObject()
			if wx.TheClipboard.GetData(data):
				return list(data.GetFilenames())
			return []
		finally:
			wx.TheClipboard.Close()
	except Exception:
		return []


class UploadSourceDialog(wx.Dialog):
	"""Lets the user paste a file path, a folder path, or a YouTube
	link, or browse for a file with the standard file picker. A
	YouTube link pasted here goes straight to the download and never
	touches the picker, so the picker cannot download its web page."""

	def __init__(self, parent):
		super().__init__(parent, title=_("Upload a file"))
		self._browsePressed = False
		mainSizer = wx.BoxSizer(wx.VERTICAL)
		label = wx.StaticText(
			self,
			label=_("Paste a file, a folder, or a YouTube link, or browse for one:"),
		)
		mainSizer.Add(label, flag=wx.ALL, border=10)
		self.textCtrl = wx.TextCtrl(self)
		mainSizer.Add(self.textCtrl, flag=wx.LEFT | wx.RIGHT | wx.EXPAND, border=10)
		self.textCtrl.SetFocus()
		# The field starts empty and is never filled in
		# automatically: nothing is pasted for the user. Pasting is
		# manual only, see onPaste: Ctrl+V with a file copied in
		# Explorer inserts the file's path, and Ctrl+V with text
		# pastes the text as usual.
		self.textCtrl.Bind(wx.EVT_TEXT_PASTE, self.onPaste)
		browseBtn = wx.Button(self, label=_("&Browse..."))
		browseBtn.Bind(wx.EVT_BUTTON, self.onBrowse)
		mainSizer.Add(browseBtn, flag=wx.ALL | wx.ALIGN_CENTER, border=10)
		btnSizer = wx.StdDialogButtonSizer()
		okBtn = wx.Button(self, id=wx.ID_OK, label=_("&OK"))
		okBtn.SetDefault()
		cancelBtn = wx.Button(self, id=wx.ID_CANCEL, label=_("Cancel"))
		btnSizer.AddButton(okBtn)
		btnSizer.AddButton(cancelBtn)
		btnSizer.Realize()
		mainSizer.Add(btnSizer, flag=wx.ALL | wx.ALIGN_CENTER, border=10)
		self.SetSizerAndFit(mainSizer)
		self.SetSize((500, self.GetSize().GetHeight()))
		self.SetEscapeId(wx.ID_CANCEL)

	def onPaste(self, evt):
		"""Manual paste only, on Ctrl+V or the context-menu Paste.
		A file copied in Explorer puts a file reference on the
		clipboard, not text, so the default paste would insert
		nothing: insert the first copied file's path at the cursor,
		replacing the current selection. With text on the clipboard
		(a YouTube link, a typed file path) the default paste runs
		unchanged. Empty or unreadable clipboard: nothing happens.
		Only file references are read here, never clipboard text."""
		try:
			copiedFiles = _getCopiedFilesFromClipboard()
		except Exception:
			copiedFiles = []
		if not copiedFiles:
			evt.Skip()
			return
		try:
			start, end = self.textCtrl.GetSelection()
			self.textCtrl.Replace(start, end, copiedFiles[0])
		except Exception:
			pass

	def onBrowse(self, evt):
		self._browsePressed = True
		self.EndModal(wx.ID_CANCEL)

	def getText(self):
		return self.textCtrl.GetValue()

	def browsePressed(self):
		return self._browsePressed


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
	scriptCategory = _("Cloud Uploader")

	def __init__(self):
		super().__init__()
		self._uploading = False
		self._progressDialog = None
		self._cancelEvent = None
		self._expiryLabel = None
		self._expirySeconds = None
		self._currentFileName = None
		self._currentHost = None
		self._currentPath = None
		self._currentExpiryCode = None
		self._currentSourceUrl = None
		# A YouTube download in progress (separate from self._uploading,
		# which only covers the actual file upload that comes after it).
		self._ytDownloading = False
		self._ytProgressDialog = None
		self._ytLastSpokenStatus = None
		self._ytCancelEvent = None
		self._ytProcess = None
		self._history = _pruneExpired(_loadHistory())
		self._selectionDialog = None
		self._historyDialog = None
		self._menuOpen = False
		self._pendingUploadPaths = []
		self._deleteAfterUploadFlag = False
		# A temp zip made when a folder was compressed for upload:
		# deleted when the upload flow ends (success or cancel),
		# kept while an upload failed so Retry still has a file.
		self._tempZipPath = None
		# Headless background recording, reachable via the NVDA+alt+o menu
		# (or a manually-assigned shortcut for script_toggleBackgroundRecord).
		self._bgRecording = False
		self._bgProcessing = False
		self._bgExcludeNVDAActive = False
		self._bgMicRecorder = None
		self._bgSysRecorder = None
		self._bgSourceMode = "mic"
		self._bgSeparateTracks = False
		self._bgStartTime = None
		self._bgStartClockOffset = 0.0
		self._bgOutputPath = None
		self._bgMicOutputPath = None
		self._bgSysOutputPath = None
		self._bgPollScheduled = False
		_pruneOldRecordings()
		gui.NVDASettingsDialog.categoryClasses.append(CloudUploaderSettingsPanel)
		self._termsVersion = TERMS_VERSION
		storedTermsVersion = config.conf["cloudUploader"]["termsAcceptedVersion"]
		if storedTermsVersion and storedTermsVersion != self._termsVersion and "." in storedTermsVersion:
			# Versions up to 4.25.1 stored the add-on's own version number
			# here (e.g. "4.25.1") instead of a manual terms-wording version.
			# Anyone with a value like that already agreed to this exact
			# wording before; migrate them silently instead of re-prompting.
			config.conf["cloudUploader"]["termsAcceptedVersion"] = self._termsVersion
			try:
				config.conf.save()
			except Exception:
				log.error("Cloud Uploader: could not save migrated terms acceptance", exc_info=True)
		elif config.conf["cloudUploader"]["termsAcceptedVersion"] != self._termsVersion:
			core.postNvdaStartup.register(self._showTermsIfNeeded)

	def _termsAccepted(self):
		return config.conf["cloudUploader"]["termsAcceptedVersion"] == self._termsVersion

	def _showTermsIfNeeded(self):
		core.postNvdaStartup.unregister(self._showTermsIfNeeded)
		if not self._termsAccepted():
			wx.CallAfter(self._showTermsDialog)

	def _showTermsDialog(self):
		try:
			gui.mainFrame.prePopup()
			dlg = TermsDialog(gui.mainFrame, self._termsVersion)
			dlg.ShowModal()
			dlg.Destroy()
			gui.mainFrame.postPopup()
		except Exception:
			log.error("Cloud Uploader: could not show terms dialog", exc_info=True)

	def terminate(self):
		try:
			if self._ytDownloading and self._ytProcess is not None:
				if self._ytCancelEvent is not None:
					self._ytCancelEvent.set()
				_terminateProcessTree(self._ytProcess)
				self._ytProcess = None
		except Exception:
			pass
		try:
			_terminateAllChildProcesses()
		except Exception:
			pass
		try:
			if self._bgRecording or self._bgMicRecorder is not None or self._bgSysRecorder is not None:
				self._abortBackgroundRecording()
		except Exception:
			pass
		try:
			gui.NVDASettingsDialog.categoryClasses.remove(CloudUploaderSettingsPanel)
		except Exception:
			pass
		super().terminate()

	def _focusExistingDialog(self, dlg):
		"""Best-effort attempt to bring dlg to the foreground. Native file
		dialogs don't reliably report IsShown()/support Raise() the way
		normal wx dialogs do, so this is not used to decide whether a
		dialog is open - only to try to help once we already know it is."""
		if dlg is None:
			return
		try:
			dlg.Raise()
			dlg.SetFocus()
		except Exception:
			pass

	def script_uploadFile(self, gesture):
		if self._menuOpen:
			return
		if not self._termsAccepted():
			ui.message(_("Please accept the Cloud Uploader terms of service first. Restart NVDA to see the notice again."))
			return
		if self._bgRecording:
			if self._bgProcessing:
				ui.message(_("Still processing the previous recording, please wait"))
				return
			self._stopBackgroundRecording()
			return
		if self._bgProcessing:
			ui.message(_("Still processing the previous recording, please wait"))
			return
		if self._uploading:
			ui.message(_("An upload is already in progress"))
			return
		if self._ytDownloading:
			ui.message(_("A YouTube download is already in progress"))
			return
		if self._selectionDialog is not None:
			self._focusExistingDialog(self._selectionDialog)
			ui.message(_("A Cloud Uploader dialog is already open"))
			return
		if self._historyDialog is not None:
			self._focusExistingDialog(self._historyDialog)
			ui.message(_("The upload history window is already open"))
			return
		if not (
			config.conf["cloudUploader"]["showRecordInMenu"]
			or config.conf["cloudUploader"]["showBackgroundInMenu"]
			or config.conf["cloudUploader"]["showHistoryInMenu"]
		):
			# Only "Upload a file" would remain; skip the menu and go straight there.
			wx.CallAfter(self._showUploadSourceDialog)
			return
		self._menuOpen = True
		wx.CallAfter(self._showMainMenu)
	script_uploadFile.__doc__ = _(
		"Open the Cloud Uploader menu: upload a file, record and upload, start "
		"background recording, or view upload history. If a background "
		"recording is already running, pressing this again stops it. If every "
		"other menu item is hidden in Settings, this goes straight to choosing "
		"a file instead of opening a one-item menu."
	)

	def _showMainMenu(self):
		gui.mainFrame.prePopup()
		try:
			menu = wx.Menu()
			uploadItem = menu.Append(wx.ID_ANY, _("&Upload a file"))
			gui.mainFrame.Bind(wx.EVT_MENU, lambda evt: self._onMenuUpload(), uploadItem)

			if config.conf["cloudUploader"]["showRecordInMenu"]:
				recordItem = menu.Append(wx.ID_ANY, _("&Record"))
				gui.mainFrame.Bind(wx.EVT_MENU, lambda evt: self._onMenuRecord(), recordItem)

			if config.conf["cloudUploader"]["showBackgroundInMenu"]:
				bgItem = menu.Append(wx.ID_ANY, _("&Background recording"))
				gui.mainFrame.Bind(wx.EVT_MENU, lambda evt: self._onMenuBackground(), bgItem)

			if config.conf["cloudUploader"]["showHistoryInMenu"]:
				historyItem = menu.Append(wx.ID_ANY, _("&History"))
				gui.mainFrame.Bind(wx.EVT_MENU, lambda evt: self._onMenuHistory(), historyItem)

			gui.mainFrame.PopupMenu(menu)
			menu.Destroy()
		finally:
			gui.mainFrame.postPopup()
			self._menuOpen = False

	def _onMenuUpload(self):
		wx.CallAfter(self._showUploadSourceDialog)

	def _onMenuRecord(self):
		wx.CallAfter(self._showRecordDialog)

	def _onMenuHistory(self):
		wx.CallAfter(self._showLinkHistory)

	def _onMenuBackground(self):
		if self._bgProcessing:
			ui.message(_("Still processing the previous recording, please wait"))
			return
		if self._bgRecording:
			self._stopBackgroundRecording()
			return
		if self._uploading:
			ui.message(_("An upload is already in progress"))
			return
		if self._selectionDialog is not None:
			self._focusExistingDialog(self._selectionDialog)
			ui.message(_("A Cloud Uploader dialog is already open"))
			return
		try:
			self._startBackgroundRecording()
		except Exception as e:
			log.error("Cloud Uploader: background recording failed: %s" % e, exc_info=True)
			ui.message(_("Cloud Uploader recording failed: {error}").format(error=e))

	def script_showLinkHistory(self, gesture):
		if not self._termsAccepted():
			ui.message(_("Please accept the Cloud Uploader terms of service first. Restart NVDA to see the notice again."))
			return
		if self._historyDialog is not None:
			self._focusExistingDialog(self._historyDialog)
			ui.message(_("The upload history window is already open"))
			return
		wx.CallAfter(self._showLinkHistory)
	script_showLinkHistory.__doc__ = _(
		"Show previously uploaded files so you can copy or open their links, remove links from history, or delete Dropbox files from Dropbox. "
		"Unassigned by default; also available from the NVDA+alt+o menu."
	)

	def script_recordAndUpload(self, gesture):
		if not self._termsAccepted():
			ui.message(_("Please accept the Cloud Uploader terms of service first. Restart NVDA to see the notice again."))
			return
		if self._uploading:
			ui.message(_("An upload is already in progress"))
			return
		if self._selectionDialog is not None:
			self._focusExistingDialog(self._selectionDialog)
			ui.message(_("A Cloud Uploader dialog is already open"))
			return
		wx.CallAfter(self._showRecordDialog)
	script_recordAndUpload.__doc__ = _(
		"Record a new voice clip and upload it. Unassigned by default; also available from the NVDA+alt+o menu."
	)

	def script_toggleBackgroundRecord(self, gesture):
		"""Start or stop a headless recording. First press starts capture with
		no window (using your default source and devices). Second press stops
		and opens the usual record dialog so you can preview, edit, and upload.
		Not bound to a key by default — the same action is available from the
		NVDA+alt+o menu ("Background recording"). This script exists so it can
		still be assigned its own shortcut manually, via Input Gestures, if
		wanted."""
		try:
			if not self._termsAccepted():
				ui.message(_("Please accept the Cloud Uploader terms of service first. Restart NVDA to see the notice again."))
				return
			if self._bgProcessing:
				ui.message(_("Still processing the previous recording, please wait"))
				return
			if self._bgRecording:
				self._stopBackgroundRecording()
				return
			if self._uploading:
				ui.message(_("An upload is already in progress"))
				return
			if self._selectionDialog is not None:
				self._focusExistingDialog(self._selectionDialog)
				ui.message(_("A Cloud Uploader dialog is already open"))
				return
			self._startBackgroundRecording()
		except Exception as e:
			log.error("Cloud Uploader: background recording toggle failed: %s" % e, exc_info=True)
			ui.message(_("Cloud Uploader recording failed: {error}").format(error=e))
	script_toggleBackgroundRecord.__doc__ = _(
		"Start or stop background voice recording. Unassigned by default; also available from the NVDA+alt+o menu."
	)

	def _scheduleBgPoll(self):
		"""Keeps feeding the waveIn/WASAPI buffers while a headless recording
		is active. Uses NVDA's core.callLater so it always runs on the main
		thread without depending on a wx.Timer owner."""
		if not self._bgRecording:
			self._bgPollScheduled = False
			return
		self._bgPollScheduled = True
		core.callLater(50, self._bgPollOnce)

	def _bgPollOnce(self):
		self._bgPollScheduled = False
		if not self._bgRecording:
			return
		if self._bgMicRecorder is not None:
			try:
				self._bgMicRecorder.poll()
			except Exception as e:
				log.error("Cloud Uploader: background mic poll failed: %s" % e)
		if self._bgSysRecorder is not None:
			try:
				self._bgSysRecorder.poll()
			except Exception as e:
				log.error("Cloud Uploader: background system poll failed: %s" % e)
		if self._bgRecording:
			self._scheduleBgPoll()

	def _abortBackgroundRecording(self):
		"""Stops devices and clears state without opening the record dialog."""
		self._bgRecording = False
		self._bgProcessing = False
		self._bgExcludeNVDAActive = False
		for rec in (self._bgMicRecorder, self._bgSysRecorder):
			if rec is not None:
				try:
					rec.abort()
				except Exception:
					pass
		self._bgMicRecorder = None
		self._bgSysRecorder = None

	def _startBackgroundRecording(self):
		sourceKey = config.conf["cloudUploader"]["recordSourceMode"] or "mic"
		if sourceKey not in ("mic", "computer", "both"):
			sourceKey = "mic"
		deviceId = config.conf["cloudUploader"]["micDeviceId"]
		systemDeviceId = config.conf["cloudUploader"]["systemDeviceId"] or None
		preferMono = config.conf["cloudUploader"]["micPreferMono"]
		separate = config.conf["cloudUploader"]["saveSeparateTracks"]

		micRecorder = None
		sysRecorder = None
		usedFallbackMicDevice = False
		usedFallbackSystemDevice = False
		try:
			if sourceKey in ("mic", "both"):
				micRecorder = _WaveInRecorder(deviceId=deviceId, preferMono=preferMono)
				micRecorder.open()
				usedFallbackMicDevice = micRecorder.usedFallbackDevice
			if sourceKey in ("computer", "both"):
				excludePid = None
				if bool(config.conf["cloudUploader"].get("excludeNVDAAudio", False)):
					excludePid = os.getpid()
				sysRecorder = _LoopbackRecorder(
					deviceId=systemDeviceId, excludeProcessId=excludePid
				)
				sysRecorder.open()
				usedFallbackSystemDevice = sysRecorder.usedFallbackDevice
		except Exception as e:
			log.error("Cloud Uploader: could not open recording device for background capture: %s" % e)
			for rec in (micRecorder, sysRecorder):
				if rec is not None:
					try:
						rec.abort()
					except Exception:
						pass
			ui.message(_("Could not start recording: {error}").format(error=e))
			return

		sysStartClock = None
		micStartClock = None
		startErrors = []
		try:
			if sysRecorder is not None and micRecorder is not None:
				barrier = threading.Barrier(2)

				def _startSys():
					try:
						barrier.wait()
						sysRecorder.startCapture()
					except Exception as e:
						startErrors.append(e)
					finally:
						nonlocal sysStartClock
						sysStartClock = time.perf_counter()

				def _startMic():
					try:
						barrier.wait()
						micRecorder.startCapture()
					except Exception as e:
						startErrors.append(e)
					finally:
						nonlocal micStartClock
						micStartClock = time.perf_counter()

				sysThread = threading.Thread(target=_startSys)
				micThread = threading.Thread(target=_startMic)
				sysThread.start()
				micThread.start()
				sysThread.join()
				micThread.join()
				if startErrors:
					raise startErrors[0]
			elif sysRecorder is not None:
				sysRecorder.startCapture()
				sysStartClock = time.perf_counter()
			elif micRecorder is not None:
				micRecorder.startCapture()
				micStartClock = time.perf_counter()
		except Exception as e:
			log.error("Cloud Uploader: could not start background capture: %s" % e)
			for rec in (micRecorder, sysRecorder):
				if rec is not None:
					try:
						rec.abort()
					except Exception:
						pass
			ui.message(_("Could not start recording: {error}").format(error=e))
			return

		alias = "nvdaCloudUploaderRec%d" % int(time.time() * 1000)
		folder = _getRecordingsFolder()
		self._bgMicRecorder = micRecorder
		self._bgSysRecorder = sysRecorder
		self._bgSourceMode = sourceKey
		self._bgSeparateTracks = separate
		self._bgStartTime = time.time()
		if micStartClock is not None and sysStartClock is not None:
			self._bgStartClockOffset = micStartClock - sysStartClock
		else:
			self._bgStartClockOffset = 0.0
		self._bgMicStartClock = micStartClock
		self._bgSysStartClock = sysStartClock
		self._bgOutputPath = os.path.join(folder, "%s.wav" % alias)
		self._bgMicOutputPath = os.path.join(folder, "%s_mic.wav" % alias)
		self._bgSysOutputPath = os.path.join(folder, "%s_system.wav" % alias)
		self._bgRecording = True
		excludeNVDA = bool(config.conf["cloudUploader"].get("excludeNVDAAudio", False))
		self._bgExcludeNVDAActive = bool(excludeNVDA and sourceKey in ("computer", "both"))
		self._scheduleBgPoll()

		if usedFallbackMicDevice and usedFallbackSystemDevice:
			ui.message(_("Background recording started using system default devices. Press NVDA+alt+o again to stop."))
		elif usedFallbackMicDevice:
			ui.message(_("Background recording started (default microphone). Press NVDA+alt+o again to stop."))
		elif usedFallbackSystemDevice:
			ui.message(_("Background recording started (default computer audio device). Press NVDA+alt+o again to stop."))
		elif getattr(self, "_bgExcludeNVDAActive", False):
			if sysRecorder is not None and getattr(sysRecorder, "usedProcessLoopback", False):
				ui.message(_("Background recording started (NVDA audio excluded). Press NVDA+alt+o again to stop."))
			else:
				ui.message(_(
					"Background recording started. Could not exclude NVDA from computer audio; "
					"NVDA will be included. Press NVDA+alt+o again to stop."
				))
		else:
			ui.message(_("Background recording started. Press NVDA+alt+o again to stop."))

	def _stopBackgroundRecording(self):
		if not self._bgRecording:
			return
		self._bgRecording = False
		self._bgExcludeNVDAActive = False
		ui.message(_("Processing recording, please wait..."))
		self._bgProcessing = True
		try:
			micRaw = self._bgMicRecorder.stop() if self._bgMicRecorder else None
			micStopClock = time.perf_counter()
			sysRaw = self._bgSysRecorder.stop() if self._bgSysRecorder else None
			sysStopClock = time.perf_counter()
			micChannels = self._bgMicRecorder.channels if self._bgMicRecorder else None
			micRate = self._bgMicRecorder.samplerate if self._bgMicRecorder else None
			micSampwidth = (self._bgMicRecorder.bitspersample // 8) if self._bgMicRecorder else 2
			sysRate = self._bgSysRecorder.samplerate if self._bgSysRecorder else None
			micWallDuration = (
				(micStopClock - self._bgMicStartClock)
				if (self._bgMicRecorder and self._bgMicStartClock is not None) else None
			)
			sysWallDuration = (
				(sysStopClock - self._bgSysStartClock)
				if (self._bgSysRecorder and self._bgSysStartClock is not None) else None
			)
		except Exception as e:
			log.error("Cloud Uploader: could not stop background recording: %s" % e)
			self._bgMicRecorder = None
			self._bgSysRecorder = None
			self._bgProcessing = False
			ui.message(_("Could not save the recording: {error}").format(error=e))
			return
		sysUsedProcessLoopback = bool(self._bgSysRecorder and getattr(self._bgSysRecorder, "usedProcessLoopback", False))
		sysFellBackFromProcessLoopback = bool(
			self._bgSysRecorder and getattr(self._bgSysRecorder, "_fellBackFromProcessLoopback", False)
		)
		if sysUsedProcessLoopback and not sysRaw:
			log.warning("Cloud Uploader: process-loopback background recording ended with no computer audio captured")
			ui.message(_(
				"Warning: no computer audio was captured, even though NVDA exclusion was on. "
				"That part of the recording may be silent - check the debug log for details."
			))
		elif sysFellBackFromProcessLoopback:
			log.warning("Cloud Uploader: this background recording fell back to normal loopback mid-way (NVDA audio included)")
			ui.message(_(
				"Note: NVDA exclusion stopped working partway through this recording, "
				"so NVDA's own speech may be included in the computer audio."
			))
		self._bgMicRecorder = None
		self._bgSysRecorder = None
		args = (
			micRaw, micChannels, micSampwidth, micRate,
			sysRaw, sysRate,
			self._bgSourceMode, self._bgSeparateTracks,
			self._bgOutputPath, self._bgMicOutputPath, self._bgSysOutputPath,
			self._bgStartClockOffset, micWallDuration, sysWallDuration,
		)
		threading.Thread(target=self._bgProcessThread, args=args, daemon=True).start()

	def _bgProcessThread(
		self, micRaw, micChannels, micSampwidth, micRate,
		sysRaw, sysRate, sourceMode, separate, outPath, micPath, sysPath,
		startClockOffset, micWallDuration=None, sysWallDuration=None,
	):
		try:
			result = _processCapturedAudio(
				micRaw, micChannels, micSampwidth, micRate,
				sysRaw, sysRate, sourceMode, separate,
				outPath, micPath, sysPath, startClockOffset,
				micWallDuration, sysWallDuration,
			)
		except Exception as e:
			log.error("Cloud Uploader: could not process background recording: %s" % e)
			wx.CallAfter(self._bgProcessFailed, str(e))
			return
		wx.CallAfter(self._bgProcessDone, result)

	def _bgProcessFailed(self, errorDetail):
		self._bgProcessing = False
		ui.message(_("Could not save the recording: {error}").format(error=errorDetail))

	def _bgProcessDone(self, result):
		self._bgProcessing = False
		# Open the usual record dialog pre-loaded with this capture.
		wx.CallAfter(self._showRecordDialogWithPreload, result)

	def _showRecordDialogWithPreload(self, preload):
		gui.mainFrame.prePopup()
		try:
			recordDlg = RecordVoiceDialog(gui.mainFrame, autoStart=False, preload=preload)
			self._selectionDialog = recordDlg
			try:
				result = recordDlg.ShowModal()
				if result == wx.ID_CANCEL:
					return
				paths = recordDlg.GetOutputPaths()
			finally:
				recordDlg.Destroy()
				self._selectionDialog = None
		finally:
			gui.mainFrame.postPopup()
		paths = [p for p in paths if p and os.path.exists(p)]
		if not paths:
			return
		if result == RESULT_KEEP_NO_UPLOAD:
			ui.message(_("Recording kept without uploading"))
			return
		deleteAfterUpload = result == RESULT_UPLOAD_NO_SAVE
		self._startUploadQueue(paths, deleteAfterUpload)

	def _showRecordDialog(self):
		gui.mainFrame.prePopup()
		try:
			try:
				autoStart = config.conf["cloudUploader"]["autoStartRecording"]
			except Exception:
				autoStart = False
			recordDlg = RecordVoiceDialog(gui.mainFrame, autoStart=autoStart)
			self._selectionDialog = recordDlg
			try:
				result = recordDlg.ShowModal()
				if result == wx.ID_CANCEL:
					return
				paths = recordDlg.GetOutputPaths()
			finally:
				recordDlg.Destroy()
				self._selectionDialog = None
		finally:
			gui.mainFrame.postPopup()
		paths = [p for p in paths if p and os.path.exists(p)]
		if not paths:
			return
		if result == RESULT_KEEP_NO_UPLOAD:
			ui.message(_("Recording kept without uploading"))
			return
		deleteAfterUpload = result == RESULT_UPLOAD_NO_SAVE
		self._startUploadQueue(paths, deleteAfterUpload)

	def _startUploadQueue(self, paths, deleteAfterUpload):
		paths = list(paths)
		if not paths:
			return
		self._pendingUploadPaths = paths[1:]
		self._deleteAfterUploadFlag = deleteAfterUpload
		self._encodeRecordingThenContinue(paths[0])

	def _encodeRecordingThenContinue(self, wavPath):
		formatKey = config.conf["cloudUploader"]["recordingFormat"]
		if formatKey == "wav":
			# Already a WAV file - nothing to encode, and no extra file with
			# a different extension gets left behind.
			self._startHostSelection(wavPath)
			return
		ffmpegPath = _findFfmpeg()
		if not ffmpegPath:
			# May be reached from the upload-completion path; ask on the
			# main thread since the question is a modal dialog.
			wx.CallAfter(self._offerFfmpegDownloadForRecording, wavPath, formatKey)
			return
		self._startEncodeThread(ffmpegPath, wavPath, formatKey)

	def _startEncodeThread(self, ffmpegPath, wavPath, formatKey):
		ui.message(_("Encoding, please wait..."))
		thread = threading.Thread(target=self._encodeThread, args=(ffmpegPath, wavPath, formatKey), daemon=True)
		thread.start()

	def _offerFfmpegDownload(self, onSuccess, onDecline):
		"""Asks whether to download ffmpeg now. Must be called on the main
		thread. If the user says yes, downloads it with a progress dialog
		and calls onSuccess(path); if the user says no, or the download is
		cancelled or fails, calls onDecline(error) with None for a plain no
		or a cancel, or the error text on failure."""
		if gui.messageBox(
			_(
				"Cloud Uploader could not find ffmpeg, a small free tool it uses "
				"to encode audio. Download the latest version now? It is about "
				"120 MB, comes from gyan.dev, and will be stored in Cloud "
				"Uploader's data folder."
			),
			_("Download ffmpeg?"),
			wx.YES | wx.NO | wx.ICON_QUESTION,
			gui.mainFrame,
		) != wx.YES:
			onDecline(None)
			return
		if not startFfmpegDownload(
			gui.mainFrame,
			lambda path: self._onFfmpegDownloaded(path, onSuccess),
			onDecline,
		):
			ui.message(_("An ffmpeg download is already in progress"))
			onDecline(None)

	def _onFfmpegDownloaded(self, path, onSuccess):
		try:
			config.conf["cloudUploader"]["ffmpegPath"] = path
			config.conf.save()
		except Exception:
			pass
		onSuccess(path)

	def _offerFfmpegDownloadForRecording(self, wavPath, formatKey):
		self._offerFfmpegDownload(
			onSuccess=lambda path: self._startEncodeThread(path, wavPath, formatKey),
			onDecline=lambda error: self._onFfmpegDeclinedForRecording(wavPath, formatKey, error),
		)

	def _onFfmpegDeclinedForRecording(self, wavPath, formatKey, error):
		if error:
			ui.message(_("Could not download ffmpeg: {error}").format(error=error))
		self._warnFfmpegNotFound(wavPath, formatKey)

	def _warnFfmpegNotFound(self, wavPath, formatKey):
		formatLabel = dict((key, label) for key, ext, label in RECORDING_FORMATS).get(formatKey, formatKey)
		gui.messageBox(
			_(
				"Cloud Uploader could not find ffmpeg, so this recording will be uploaded as a WAV file "
				"instead of {format}. If ffmpeg is installed, open NVDA's settings, go to Cloud Uploader, and "
				"set the path to ffmpeg.exe there; leave it blank to have Cloud Uploader search your PATH "
				"and a few common install locations automatically."
			).format(format=formatLabel),
			_("ffmpeg not found"),
			wx.OK | wx.ICON_WARNING,
			gui.mainFrame,
		)
		self._startHostSelection(wavPath)

	def _encodeThread(self, ffmpegPath, wavPath, formatKey):
		ext = dict((key, ext) for key, ext, label in RECORDING_FORMATS).get(formatKey, ".mp3")
		outPath = os.path.splitext(wavPath)[0] + ext
		qualityKey = config.conf["cloudUploader"]["audioQuality"]
		preset = dict((key, (bitrate, rate, comp)) for key, label, bitrate, rate, comp in AUDIO_QUALITY_LEVELS).get(
			qualityKey, AUDIO_QUALITY_LEVELS[-1][2:]
		)
		bitrate, sampleRate, compressionLevel = preset
		try:
			if formatKey == "flac":
				_encodeToFlac(ffmpegPath, wavPath, outPath, compressionLevel, sampleRate)
			else:
				_encodeToMp3(ffmpegPath, wavPath, outPath, bitrate, sampleRate)
			# Keep only the file in the format the user chose - don't leave
			# the original WAV lying around alongside it.
			try:
				os.remove(wavPath)
			except Exception:
				pass
			wx.CallAfter(self._startHostSelection, outPath)
		except Exception as e:
			log.error("Cloud Uploader: %s encoding failed: %s" % (formatKey, e))
			wx.CallAfter(self._warnEncodingFailed, wavPath, str(e), formatKey)

	def _warnEncodingFailed(self, wavPath, errorDetail, formatKey):
		formatLabel = dict((key, label) for key, ext, label in RECORDING_FORMATS).get(formatKey, formatKey)
		gui.messageBox(
			_(
				"Encoding to {format} failed, so this recording will be uploaded as a WAV file instead. "
				"ffmpeg reported:\n\n{error}"
			).format(format=formatLabel, error=errorDetail or _("(no output)")),
			_("Encoding failed"),
			wx.OK | wx.ICON_WARNING,
			gui.mainFrame,
		)
		self._startHostSelection(wavPath)

	def _showUploadSourceDialog(self):
		"""Opens the upload source dialog: paste a file path, a folder
		path, or a YouTube link, or press Browse for the standard file
		picker. A YouTube link pasted here goes straight to the
		download and never touches the picker, so the picker cannot
		download its web page. A folder pasted here asks whether to
		compress it and upload the zip."""
		gui.mainFrame.prePopup()
		try:
			sourceDlg = UploadSourceDialog(gui.mainFrame)
			self._selectionDialog = sourceDlg
			try:
				result = sourceDlg.ShowModal()
				text = sourceDlg.getText()
				browsePressed = sourceDlg.browsePressed()
			finally:
				sourceDlg.Destroy()
				self._selectionDialog = None
		finally:
			gui.mainFrame.postPopup()
		if browsePressed:
			self._showStandardFileDialog()
			return
		if result != wx.ID_OK:
			return
		self._routePastedText(text)

	def _routePastedText(self, text):
		"""Routes text from the upload source dialog: a YouTube link
		starts a YouTube download straight away, an existing file is
		uploaded as-is (files are never zipped), a folder asks
		whether to compress it and upload the zip, and empty text
		opens the picker for browsing."""
		text = (text or "").strip()
		# Windows "Copy as path" wraps text in double quotes.
		if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
			text = text[1:-1]
		url = _isYouTubeUrl(text)
		if url:
			self._startYouTubeDownload(url)
			return
		if not text:
			# Empty field: open the picker for browsing. The
			# clipboard is never read here.
			self._showStandardFileDialog()
			return
		if os.path.isfile(text):
			self._pendingUploadPaths = []
			self._deleteAfterUploadFlag = False
			started = self._startHostSelection(text)
			if not started:
				self._deleteTempZip()
			return
		if os.path.isdir(text):
			if gui.messageBox(
				_("This is a folder, so it has to be compressed before uploading."),
				_("Compress and upload?"),
				wx.YES | wx.NO | wx.ICON_QUESTION,
				gui.mainFrame,
			) != wx.YES:
				# No: back to the upload source dialog so the user
				# can pick something else.
				self._showUploadSourceDialog()
				return
			self._pendingUploadPaths = []
			self._deleteAfterUploadFlag = False
			try:
				zipPath = self._zipForUpload(text)
			except Exception as e:
				log.error("Cloud Uploader: could not zip folder: %s" % e)
				gui.messageBox(
					_("Could not zip the folder: {error}").format(error=e),
					_("Could not zip"),
					wx.OK | wx.ICON_ERROR,
					gui.mainFrame,
				)
				return
			started = self._startHostSelection(zipPath)
			if not started:
				self._deleteTempZip()
			return
		ui.message(_("That is not a YouTube link, a file, or a folder."))

	def _zipForUpload(self, sourcePath):
		"""Zips a folder for upload and remembers the temp zip so it
		can be deleted when the upload flow ends. Returns the zip
		path."""
		zipPath = _createZipArchive(sourcePath)
		self._tempZipPath = zipPath
		return zipPath

	def _showStandardFileDialog(self, defaultDir=None):
		"""Opens the standard file picker, for browsing for a file
		only. Reached from the upload source dialog's Browse button,
		or when the dialog's text field was left empty. Links are
		pasted in the dialog, never in the picker; if a link is
		pasted into the file name field anyway, the picker downloads
		its web page instead of handing the link back, and that
		downloaded page is sorted out by _handlePickerDownloadedPage."""
		gui.mainFrame.prePopup()
		try:
			fileDlg = wx.FileDialog(
				gui.mainFrame,
				message=_("Select a file to upload"),
				wildcard=_("All files") + " (*.*)|*.*",
				style=wx.FD_OPEN,
				defaultDir=defaultDir or "",
			)
			self._selectionDialog = fileDlg
			try:
				if fileDlg.ShowModal() != wx.ID_OK:
					return
				path = fileDlg.GetPath()
				typedName = fileDlg.GetFilename()
			finally:
				fileDlg.Destroy()
				self._selectionDialog = None
		finally:
			gui.mainFrame.postPopup()
		self._handlePickedText(path, typedName)

	def _handlePickerDownloadedPage(self, path):
		"""Checks whether a file the picker returned is actually a web
		page the picker downloaded itself. That is what the Windows
		file picker does when a https link is pasted into the file
		name field: the page lands as a temp file called watch[1]
		instead of the link coming back. When the page carries no
		video ID, the link is read from the clipboard instead (the
		user copied it to paste it) and the audio is downloaded
		from there. Returns True when the file was handled here (a
		YouTube download was started, or the user was told the page
		could not be read), and False when the file should be
		uploaded normally."""
		try:
			with open(path, "rb") as f:
				head = f.read(2048)
		except Exception:
			return False
		# HTML detection: optional UTF-8 BOM, then <!DOCTYPE html or
		# <html (case-insensitive). Anything else is a normal file.
		try:
			headText = head.decode("utf-8", errors="ignore")
		except Exception:
			return False
		stripped = headText.lstrip("\ufeff \t\r\n")
		lower = stripped.lower()
		if not (lower.startswith("<!doctype html") or lower.startswith("<html")):
			return False
		try:
			with open(path, "rb") as f:
				page = f.read(2 * 1024 * 1024).decode("utf-8", errors="ignore")
		except Exception:
			return False
		videoId, strong = _videoIdFromYouTubePageText(page)
		pickerPage = _looksLikePickerDownloadedPage(path)
		if videoId and (strong or pickerPage):
			# This was a pasted YouTube link the picker downloaded as
			# a page: download the audio from it instead. Only remove
			# the temp file when it clearly came from the picker; a
			# page the user saved themselves stays untouched.
			if pickerPage:
				try:
					os.remove(path)
				except Exception:
					pass
			ui.message(_("Downloading audio from YouTube."))
			self._startYouTubeDownload("https://www.youtube.com/watch?v=" + videoId)
			return True
		if pickerPage:
			# A picker-downloaded page, but no video could be read
			# from it. The link the user pasted is most likely still
			# on the clipboard (they copied it to paste it), so try
			# that before giving up - the page itself is never
			# uploaded either way.
			clipUrl = None
			try:
				clipText = api.getClipText() or ""
			except Exception:
				clipText = ""
			clipText = (clipText or "").strip()
			# Windows "Copy as path" wraps text in double quotes.
			if len(clipText) >= 2 and clipText[0] == '"' and clipText[-1] == '"':
				clipText = clipText[1:-1]
			clipUrl = _isYouTubeUrl(clipText)
			if clipUrl:
				try:
					os.remove(path)
				except Exception:
					pass
				ui.message(_("Downloading audio from YouTube."))
				self._startYouTubeDownload(clipUrl)
				return True
			try:
				os.remove(path)
			except Exception:
				pass
			gui.messageBox(
				_(
					"The file picker downloaded the YouTube web page instead of the video, "
					"and the video could not be read from that page, so nothing was uploaded."
				),
				_("Could not read the YouTube link"),
				wx.OK | wx.ICON_WARNING,
				gui.mainFrame,
			)
			return True
		# A genuine HTML file with no YouTube video in it: upload it
		# as a normal file.
		return False

	def _handlePickedText(self, path, typedName):
		"""Routes what the user entered in the file picker: a YouTube
		link starts a YouTube download, an existing file is uploaded,
		a folder reopens the picker in that folder."""
		# The user may have pasted a YouTube link into the file name
		# field. Check the raw typed name first: GetPath() can
		# prepend the picker's current folder to pasted text.
		for candidate in (typedName, path):
			url = _isYouTubeUrl((candidate or "").strip())
			if url:
				self._startYouTubeDownload(url)
				return
		# The picker may have prepended its current folder to a pasted
		# link, hiding the URL inside the path - try the URL part.
		if path and "http" in path:
			url = _isYouTubeUrl(path[path.index("http"):].strip())
			if url:
				self._startYouTubeDownload(url)
				return
		if path and os.path.isfile(path):
			if self._handlePickerDownloadedPage(path):
				return
			self._pendingUploadPaths = []
			self._deleteAfterUploadFlag = False
			self._startHostSelection(path)
			return
		# A pasted path (Windows "Copy as path" wraps it in quotes).
		text = (typedName or "").strip()
		if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
			text = text[1:-1]
		if text and os.path.isfile(text):
			self._pendingUploadPaths = []
			self._deleteAfterUploadFlag = False
			self._startHostSelection(text)
			return
		if text and os.path.isdir(text):
			self._showStandardFileDialog(defaultDir=text)
			return
		ui.message(_("That is not a YouTube link, a file, or a folder."))

	def _startYouTubeDownload(self, url):
		"""Starts a YouTube audio download in a background thread. Makes
		sure ffmpeg is available (unless the audio is uploaded without
		converting it, which needs no ffmpeg) and yt-dlp is installed
		first (asking before downloading ffmpeg or yt-dlp)."""
		if self._uploading:
			ui.message(_("An upload is already in progress"))
			return
		if self._ytDownloading:
			ui.message(_("A YouTube download is already in progress"))
			return
		if not config.conf["cloudUploader"]["convertYouTubeToMp3"]:
			# No conversion: the audio is uploaded exactly as
			# downloaded, so no ffmpeg is needed at all - skip the
			# ffmpeg check entirely.
			self._startYouTubeDownloadWithFfmpeg(url, None)
			return
		ffmpegPath = _findFfmpeg()
		if not ffmpegPath:
			self._offerFfmpegDownload(
				onSuccess=lambda path: self._startYouTubeDownloadWithFfmpeg(url, path),
				onDecline=lambda error: self._warnFfmpegNotFoundForYouTube(error, url),
			)
			return
		self._startYouTubeDownloadWithFfmpeg(url, ffmpegPath)

	def _warnFfmpegNotFoundForYouTube(self, error, url):
		if error:
			ui.message(_("Could not download ffmpeg: {error}").format(error=error))
		gui.messageBox(
			_(
				"Cloud Uploader could not find ffmpeg, so this audio will be downloaded in its "
				"original format (usually Opus) and uploaded that way, even though \"Convert "
				"YouTube audio to MP3\" is checked. If ffmpeg is installed, open NVDA's settings, "
				"go to Cloud Uploader, and set the path to ffmpeg.exe there; leave it blank to have "
				"Cloud Uploader search your PATH and a few common install locations automatically."
			),
			_("ffmpeg not found"),
			wx.OK | wx.ICON_WARNING,
			gui.mainFrame,
		)
		# No ffmpeg: fall back to the unconverted download, exactly as
		# if the conversion setting were off for this download only.
		self._startYouTubeDownloadWithFfmpeg(url, None, convert=False)

	def _startYouTubeDownloadWithFfmpeg(self, url, ffmpegPath, convert=None):
		if _isWindows7() and _getInstalledQuickJsVersion() is None:
			# QuickJS is needed for YouTube downloads on Windows 7.
			self._offerQuickJsDownload(
				onSuccess=lambda path: self._startYouTubeDownloadWithQuickJs(url, ffmpegPath, convert),
				onDecline=lambda error: self._warnQuickJsNotFound(error),
			)
			return
		self._startYouTubeDownloadWithQuickJs(url, ffmpegPath, convert)

	def _offerQuickJsDownload(self, onSuccess, onDecline):
		"""Asks whether to download QuickJS now. Must be called on the
		main thread. If the user says yes, downloads it with a progress
		dialog and calls onSuccess(path); if the user says no, or the
		download is cancelled or fails, calls onDecline(error) with None
		for a plain no or a cancel, or the error text on failure."""
		message = _(
			"Since you're using Windows 7, I need one other tool called "
			"QuickJS to download audio from YouTube. Do you want to "
			"download it now? It is a small free tool, about 2 MB, from "
			"GitHub, and will be stored in Cloud Uploader's data folder."
		)
		title = _("Download QuickJS?")
		if gui.messageBox(
			message,
			title,
			wx.YES | wx.NO | wx.ICON_QUESTION,
			gui.mainFrame,
		) != wx.YES:
			onDecline(None)
			return
		if not startQuickJsDownload(gui.mainFrame, onSuccess, onDecline):
			ui.message(_("A QuickJS setup is already in progress"))
			onDecline(None)

	def _warnQuickJsNotFound(self, error):
		if error:
			ui.message(_("Could not set up QuickJS: {error}").format(error=error))
		gui.messageBox(
			_(
				"YouTube downloads on Windows 7 need QuickJS, a small free "
				"tool that solves YouTube's puzzles before the audio can be "
				"downloaded. Without it, YouTube downloads will not work on "
				"this computer."
			),
			_("QuickJS not found"),
			wx.OK | wx.ICON_WARNING,
			gui.mainFrame,
		)

	def _startYouTubeDownloadWithQuickJs(self, url, ffmpegPath, convert=None):
		self._currentSourceUrl = url
		if not os.path.isfile(_getYtDlpPath()):
			if _isWindows7():
				consentMessage = _(
					"Cloud Uploader needs yt-dlp, a small free tool, to download "
					"audio from YouTube. Download the Windows 7 build (an "
					"unofficial build made for Windows 7) from GitHub now? It "
					"will be stored in Cloud Uploader's data folder and updated "
					"automatically when YouTube changes break it."
				)
			else:
				consentMessage = _(
					"Cloud Uploader needs yt-dlp, a small free tool, to download "
					"audio from YouTube. Download the latest version from GitHub "
					"now? It will be stored in Cloud Uploader's data folder and "
					"updated automatically when YouTube changes break it."
				)
			if gui.messageBox(
				consentMessage,
				_("Download yt-dlp?"),
				wx.YES | wx.NO | wx.ICON_QUESTION,
				gui.mainFrame,
			) != wx.YES:
				self._currentSourceUrl = None
				return
		self._ytDownloading = True
		self._ytCancelEvent = _CancelToken()
		self._ytProcess = None
		self._ytLastSpokenStatus = None
		gui.mainFrame.prePopup()
		self._ytProgressDialog = UploadProgressDialog(
			gui.mainFrame,
			_("YouTube download"),
			_("Downloading audio from YouTube..."),
		)
		self._ytProgressDialog.setOnCancel(self._onYtProgressDialogCancelRequested)
		self._ytProgressDialog.Show()
		self._ytProgressDialog.SetFocus()
		thread = threading.Thread(
			target=self._youTubeDownloadThread, args=(url, ffmpegPath, False, convert), daemon=True
		)
		thread.start()

	def _onYtProgressDialogCancelRequested(self):
		if self._ytCancelEvent is not None:
			self._ytCancelEvent.set()
		proc = self._ytProcess
		if proc is not None:
			_terminateProcessTree(proc)

	def _speakYtStatus(self, message):
		"""Speaks the status words of a YouTube progress message once
		per phase ("Downloading audio", "Converting to MP3"), never
		the percent. Must run on the main thread: call it directly
		there, or post it with wx.CallAfter from a background thread.
		_updateYtProgress shares the _ytLastSpokenStatus tracker, so
		a status spoken here is not repeated by the per-percent
		callback, and vice versa."""
		status = _progressStatus(message)
		if status and status != self._ytLastSpokenStatus:
			self._ytLastSpokenStatus = status
			ui.message(status)

	def _updateYtProgress(self, percent, message):
		if not self._ytProgressDialog:
			return
		# Speak the phase status FIRST, before the gauge moves: NVDA
		# announces the gauge's new value natively, and if that
		# announcement is queued first it can drown the status.
		# The status is spoken once per phase (see _speakYtStatus);
		# the percent is never spoken.
		self._speakYtStatus(message)
		try:
			self._ytProgressDialog.updateProgress(percent, message)
		except RuntimeError:
			return

	def _onYtDlpDownloadProgress(self, percent):
		wx.CallAfter(
			self._updateYtProgress,
			percent,
			_("Downloading yt-dlp: {percent}%").format(percent=percent),
		)

	def _youTubeDownloadThread(self, url, ffmpegPath, retried, convert=None):
		try:
			mp3Path = self._runYtDlpDownload(url, ffmpegPath, retried, convert)
		except UploadCancelledError:
			wx.CallAfter(self._onYouTubeCancelled)
			return
		except _YouTubeConversionError as e:
			log.error("Cloud Uploader: YouTube conversion failed: %s" % e)
			wx.CallAfter(self._onYouTubeConversionError, str(e))
			return
		except Exception as e:
			log.error("Cloud Uploader: YouTube download failed: %s" % e)
			wx.CallAfter(self._onYouTubeError, str(e))
			return
		wx.CallAfter(self._onYouTubeComplete, mp3Path)

	def _runYtDlpDownload(self, url, ffmpegPath, retried, convert=None):
		"""Downloads the audio of url with yt-dlp as-is, then converts it
		to MP3 with ffmpeg (see _convertDownloadedAudioToMp3) unless
		the user turned that off (then the audio is kept exactly as
		downloaded, usually Opus in a .webm file). convert overrides
		the setting for this one download when it is not None: the
		ffmpeg-missing fallback passes False so the download still goes
		ahead unconverted even though the setting is on. Returns the path
		of the finished file, in the downloads folder. Raises
		UploadCancelledError on cancel, or Exception with yt-dlp's own
		error text on failure. Retried once with a fresh yt-dlp if the
		failure looks like an outdated extractor and a newer version
		exists; if yt-dlp is already up to date, the failure is raised
		plainly instead of re-downloading a copy that would change
		nothing."""
		exePath = _getYtDlpPath()
		if not os.path.isfile(exePath) or _getInstalledYtDlpVersion() is None:
			# Missing, or present but won't run - (re)download it first.
			wx.CallAfter(self._updateYtProgress, 0, _("Downloading yt-dlp..."))
			_downloadedPath, usedFallback = _downloadYtDlpExe(self._onYtDlpDownloadProgress, self._ytCancelEvent)
			exePath = _getYtDlpPath()
			if usedFallback:
				wx.CallAfter(
					ui.message,
					_(
						"The Windows 7 build of yt-dlp could not be downloaded, so the "
						"older official version {version} was installed instead. It may "
						"not work with current YouTube."
					).format(version=YTDLP_WIN7_VERSION),
				)
		tmpDir = tempfile.mkdtemp(prefix="cloudUploaderYt-")
		try:
			if convert is None:
				convert = config.conf["cloudUploader"]["convertYouTubeToMp3"]
			args = [
				exePath,
				"--no-playlist",
				"--newline",
				"--no-warnings",
				"-f", "bestaudio/best",
			]
			# No -x here: yt-dlp downloads the audio as-is, and the
			# add-on converts it to MP3 itself afterwards (see
			# _convertDownloadedAudioToMp3), so the conversion can
			# show a real progress bar instead of hiding inside
			# yt-dlp's "[ExtractAudio]" phase.
			args += [
				"-o", os.path.join(tmpDir, "%(title)s.%(ext)s"),
				url,
			]
			if _isWindows7():
				# Point yt-dlp at the QuickJS downloaded earlier: YouTube
				# downloads need an external JavaScript runtime now.
				quickJsPath = _getQuickJsPath()
				if os.path.isfile(quickJsPath):
					args.extend(["--js-runtimes", "quickjs:%s" % quickJsPath])
			# Say the phase out loud now, before the download starts:
			# the first progress line can follow milliseconds later,
			# and its gauge announcement can drown a status spoken
			# from inside the per-percent flood. Posted to the main
			# thread (this runs in the download thread). The message
			# is the same percent message the callback uses, with
			# percent 0: _speakYtStatus speaks only the status
			# words, never the number. The callback shares the
			# tracker, so this is not repeated.
			wx.CallAfter(
				self._speakYtStatus,
				_("Downloading audio: {percent}%").format(percent=0),
			)
			creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
			proc = subprocess.Popen(
				args,
				stdout=subprocess.PIPE,
				stderr=subprocess.STDOUT,
				creationflags=creationflags,
			)
			self._ytProcess = proc
			_registerChildProcess(proc)
			outputLines = []
			try:
				for rawLine in proc.stdout:
					if self._ytCancelEvent is not None and self._ytCancelEvent.is_set():
						_terminateProcessTree(proc)
						raise UploadCancelledError()
					try:
						line = rawLine.decode("utf-8", errors="replace").strip()
					except Exception:
						continue
					if not line:
						continue
					outputLines.append(line)
					match = _YTDLP_DOWNLOAD_PROGRESS_RE.search(line)
					if match:
						try:
							percent = int(float(match.group(1)))
						except Exception:
							percent = 0
						wx.CallAfter(
							self._updateYtProgress,
							percent,
							_("Downloading audio: {percent}%").format(percent=percent),
						)
			finally:
				# Always waited on, even on cancel or error: a
				# terminated yt-dlp must not be left behind, and any
				# child it spawned (qjs.exe on Windows 7) is killed
				# with it by _terminateProcessTree above.
				self._ytProcess = None
				try:
					proc.wait(timeout=10)
				except Exception:
					_terminateProcessTree(proc)
					try:
						proc.wait(timeout=5)
					except Exception:
						pass
				_unregisterChildProcess(proc)
			if self._ytCancelEvent is not None and self._ytCancelEvent.is_set():
				raise UploadCancelledError()
			if proc.returncode != 0:
				output = "\n".join(outputLines)
				if not retried and _isExtractorError(output):
					if _isWindows7() and _getInstalledYtDlpVersion() == YTDLP_WIN7_VERSION:
						# The last-resort old official version is installed
						# (the Windows 7 fork could not be downloaded);
						# re-downloading would only fetch the same frozen
						# version again, so do not retry: say plainly that
						# it cannot be updated further on Windows 7.
						log.warning("Cloud Uploader: yt-dlp extractor failed on Windows 7; the pinned version cannot be updated")
						raise Exception(
							_(
								"{summary} The Windows 7 version of yt-dlp is frozen at "
								"version {version} and cannot be updated."
							).format(summary=_ytDlpErrorSummary(output), version=YTDLP_WIN7_VERSION)
						)
					# Only re-download when a newer version actually exists:
					# if yt-dlp is already up to date, a fresh copy would
					# change nothing, so fail plainly instead. If the
					# latest version cannot be determined, or either
					# version cannot be parsed, fall through to the
					# re-download below: a fresh copy may still fix it.
					installedVersion = _getInstalledYtDlpVersion()
					latestVersion = _getLatestYtDlpVersion()
					installedParsed = _parseYtDlpVersion(installedVersion)
					latestParsed = _parseYtDlpVersion(latestVersion)
					if (
						installedParsed is not None
						and latestParsed is not None
						and installedParsed >= latestParsed
					):
						log.warning("Cloud Uploader: yt-dlp extractor failed, but yt-dlp is already up to date; not re-downloading")
						raise Exception(
							_(
								"yt-dlp is already up to date, but the download still failed: {summary}"
							).format(summary=_ytDlpErrorSummary(output))
						)
					log.warning("Cloud Uploader: yt-dlp extractor failed, updating yt-dlp and retrying once")
					wx.CallAfter(
						self._updateYtProgress, 0, _("yt-dlp looks out of date, updating it...")
					)
					_downloadYtDlpExe(self._onYtDlpDownloadProgress, self._ytCancelEvent)
					return self._runYtDlpDownload(url, ffmpegPath, True, convert)
				raise Exception(_ytDlpErrorSummary(output))
			# Find the finished audio file in the temp dir. yt-dlp
			# downloads it as-is now, whatever YouTube's best audio
			# is, usually Opus in a .webm file, sometimes AAC in .m4a.
			exts = (".webm", ".m4a", ".opus", ".ogg", ".mp3", ".wav", ".flac", ".aac")
			audioFiles = [
				os.path.join(tmpDir, name)
				for name in os.listdir(tmpDir)
				if name.lower().endswith(exts)
			]
			if not audioFiles:
				raise Exception(_("yt-dlp finished but no audio file was created."))
			audioFiles.sort(key=lambda p: os.path.getmtime(p))
			srcPath = audioFiles[-1]
			if convert:
				if srcPath.lower().endswith(".mp3"):
					# Already MP3: nothing to convert.
					pass
				else:
					qualityKey = config.conf["cloudUploader"]["audioQuality"]
					bitrate = dict(
						(key, br) for key, label, br, rate, comp in AUDIO_QUALITY_LEVELS
					).get(qualityKey, "320k")
					srcPath = self._convertDownloadedAudioToMp3(srcPath, ffmpegPath, bitrate)
			destPath = _uniquePath(os.path.join(_getDownloadsFolder(), os.path.basename(srcPath)))
			shutil.move(srcPath, destPath)
			return destPath
		finally:
			shutil.rmtree(tmpDir, ignore_errors=True)

	def _convertDownloadedAudioToMp3(self, srcPath, ffmpegPath, bitrate):
		"""Converts a downloaded YouTube audio file to MP3 with ffmpeg,
		showing a real determinate progress bar in the YouTube
		progress dialog. Progress comes from ffmpeg's own stderr:
		its Duration: line gives the total length, and its -progress
		out_time_us lines (about twice a second) give how far the
		encode has got; the gauge is updated only when the percent
		changes, and only the phase status ("Converting to MP3") is
		spoken once when it starts — never the percent: NVDA
		announces the gauge's changes natively, so speaking the
		percent would only repeat it. Works on
		Windows 7 as well as newer Windows: plain subprocess and
		stderr parsing, no newer OS API. Cancelling (Cancel button
		or Escape) sets the cancel token: the read loop kills ffmpeg
		and raises UploadCancelledError, and the partial MP3 is left
		in the temp dir, which the caller removes - nothing reaches
		the downloads folder, so the keep-youTube cleanup has
		nothing to delete, exactly as when a download is cancelled.
		Raises _YouTubeConversionError on failure, with ffmpeg's
		last error lines. ffmpeg is given the same 600 s timeout as
		the other encodes."""
		base, _ext = os.path.splitext(srcPath)
		destPath = base + ".mp3"
		args = [
			ffmpegPath,
			"-y",
			"-i", srcPath,
			"-vn",
			"-progress", "pipe:2",
			"-nostats",
			"-codec:a", "libmp3lame",
			"-b:a", bitrate,
			destPath,
		]
		# Say the phase out loud now, before ffmpeg starts: the first
		# progress line can follow milliseconds later, and its gauge
		# announcement can drown a status spoken from inside the
		# per-percent flood. Posted to the main thread (this runs in
		# the download thread). The message is the same percent
		# message the callback uses, with percent 0: _speakYtStatus
		# speaks only the status words, never the number. The
		# callback shares the tracker, so this is not repeated. The
		# 0% _updateYtProgress call below stays: it resets the gauge
		# and shows "Converting to MP3..." in the dialog.
		wx.CallAfter(
			self._speakYtStatus,
			_("Converting to MP3: {percent}%").format(percent=0),
		)
		creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
		proc = subprocess.Popen(
			args,
			stdin=subprocess.DEVNULL,
			stdout=subprocess.DEVNULL,
			stderr=subprocess.PIPE,
			creationflags=creationflags,
		)
		# The conversion is now the running child: the Cancel button
		# and NVDA shutdown kill it through this pointer and the
		# child-process registry, just like the yt-dlp download.
		self._ytProcess = proc
		_registerChildProcess(proc)
		startTime = time.monotonic()
		duration = None
		lastPercent = -1
		lastErrorLines = []
		wx.CallAfter(self._updateYtProgress, 0, _("Converting to MP3..."))
		try:
			for rawLine in proc.stderr:
				if self._ytCancelEvent is not None and self._ytCancelEvent.is_set():
					_terminateProcessTree(proc)
					raise UploadCancelledError()
				if time.monotonic() - startTime > _FFMPEG_TIMEOUT_SECONDS:
					_terminateProcessTree(proc)
					raise _YouTubeConversionError(_("ffmpeg did not finish in time and was stopped."))
				try:
					line = rawLine.decode("utf-8", errors="replace").strip()
				except Exception:
					continue
				if not line:
					continue
				lastErrorLines.append(line)
				if len(lastErrorLines) > 5:
					lastErrorLines.pop(0)
				if duration is None:
					duration = _parseFfmpegDuration(line)
				elapsed = _parseFfmpegElapsed(line)
				if elapsed is None:
					continue
				percent = _ffmpegConversionPercent(elapsed, duration)
				if percent is None or percent == lastPercent:
					continue
				lastPercent = percent
				wx.CallAfter(
					self._updateYtProgress,
					percent,
					_("Converting to MP3: {percent}%").format(percent=percent),
				)
		finally:
			# Always waited on, even on cancel or error: a
			# terminated ffmpeg must not be left behind.
			self._ytProcess = None
			try:
				proc.wait(timeout=10)
			except Exception:
				_terminateProcessTree(proc)
				try:
					proc.wait(timeout=5)
				except Exception:
					pass
			_unregisterChildProcess(proc)
		if self._ytCancelEvent is not None and self._ytCancelEvent.is_set():
			raise UploadCancelledError()
		if proc.returncode != 0:
			detail = " ".join(lastErrorLines).strip()
			if detail:
				raise _YouTubeConversionError(detail)
			raise _YouTubeConversionError(_("Unknown error"))
		return destPath

	def _closeYtProgressDialog(self):
		if self._ytProgressDialog:
			dlg = self._ytProgressDialog
			self._ytProgressDialog = None
			try:
				dlg.stopTimer()
				dlg.Hide()
			except Exception:
				pass
			gui.mainFrame.postPopup()
			wx.CallAfter(dlg.Destroy)

	def _deleteTempZip(self):
		"""Deletes the temp zip made when a folder was compressed
		for upload, if there is one. Called when the upload flow
		ends (success or cancel, or backing out before any upload);
		never called on an upload failure, so the zip stays and the
		Retry flow still has a file to retry with."""
		if not self._tempZipPath:
			return
		try:
			if os.path.exists(self._tempZipPath):
				os.remove(self._tempZipPath)
		except Exception as e:
			log.error("Cloud Uploader: could not remove temp zip: %s" % e)
		self._tempZipPath = None

	def _deleteUnkeptYouTubeDownload(self, path):
		"""Deletes a downloaded YouTube audio file when the user asked
		not to keep it. Used when the YouTube flow ends before a
		successful upload (host/expiry choice cancelled, upload
		cancelled): with the box checked the file is always kept. A
		failed upload never reaches this helper, so the file stays and
		can be retried without re-downloading."""
		if config.conf["cloudUploader"].get("keepYouTubeDownload", True):
			return
		if not path:
			return
		try:
			if os.path.exists(path):
				os.remove(path)
		except Exception as e:
			log.error("Cloud Uploader: could not remove YouTube download: %s" % e)

	def _onYouTubeComplete(self, mp3Path):
		self._closeYtProgressDialog()
		self._ytDownloading = False
		ui.message(_("Download complete, choose where to upload it"))
		self._pendingUploadPaths = []
		# The downloaded file is deleted after a successful upload
		# only when the user asked not to keep it. An upload failure
		# never deletes it: that path resets this flag so the file
		# stays for a retry. Cancelling or closing the flow before
		# the upload, or cancelling the upload itself, deletes it
		# too when keeping is off (see below and _onCancelled).
		self._deleteAfterUploadFlag = not config.conf["cloudUploader"]["keepYouTubeDownload"]
		started = self._startHostSelection(mp3Path, sourceUrl=self._currentSourceUrl)
		if not started:
			# Backed out of the host/expiry choice before any upload
			# started: nothing will clean the file up later.
			self._deleteUnkeptYouTubeDownload(mp3Path)
			self._deleteAfterUploadFlag = False
			self._currentSourceUrl = None

	def _onYouTubeError(self, message):
		self._closeYtProgressDialog()
		self._ytDownloading = False
		self._currentSourceUrl = None
		gui.messageBox(
			_("Could not download the audio from YouTube: {error}").format(error=message),
			_("YouTube download failed"),
			wx.OK | wx.ICON_ERROR,
			gui.mainFrame,
		)

	def _onYouTubeConversionError(self, message):
		self._closeYtProgressDialog()
		self._ytDownloading = False
		self._currentSourceUrl = None
		gui.messageBox(
			_("Could not convert the downloaded audio to MP3: {error}").format(error=message),
			_("YouTube conversion failed"),
			wx.OK | wx.ICON_ERROR,
			gui.mainFrame,
		)

	def _onYouTubeCancelled(self):
		self._closeYtProgressDialog()
		self._ytDownloading = False
		self._currentSourceUrl = None
		ui.message(_("YouTube download cancelled"))

	def _startHostSelection(self, path, sourceUrl=None):
		"""Returns True when the upload was started, False when the user
		backed out of the host/expiry choice before any upload."""
		self._currentSourceUrl = sourceUrl
		hostKey = config.conf["cloudUploader"]["defaultHost"]
		host = HOSTS_BY_KEY.get(hostKey)
		if host is None:
			return self._chooseHost(path)
		return self._chooseExpiry(path, host)

	def _chooseHost(self, path):
		gui.mainFrame.prePopup()
		try:
			choiceDlg = HostChoiceDialog(gui.mainFrame, ALL_HOSTS)
			self._selectionDialog = choiceDlg
			try:
				if choiceDlg.ShowModal() != wx.ID_OK:
					return False
				index = choiceDlg.GetSelection()
			finally:
				choiceDlg.Destroy()
				self._selectionDialog = None
		finally:
			gui.mainFrame.postPopup()
		if index < 0 or index >= len(ALL_HOSTS):
			return False
		return self._chooseExpiry(path, ALL_HOSTS[index])

	def _chooseExpiry(self, path, host):
		if len(host.expiryOptions) == 1:
			expiryLabel, expiryCode, seconds = host.expiryOptions[0]
			self._startUpload(path, host, expiryCode, expiryLabel, seconds)
			return True
		gui.mainFrame.prePopup()
		try:
			choiceDlg = wx.SingleChoiceDialog(
				gui.mainFrame,
				_("How long should the download link stay active?"),
				_("Link expiry"),
				[label for label, code, seconds in host.expiryOptions],
			)
			self._selectionDialog = choiceDlg
			try:
				if choiceDlg.ShowModal() != wx.ID_OK:
					return False
				index = choiceDlg.GetSelection()
			finally:
				choiceDlg.Destroy()
				self._selectionDialog = None
		finally:
			gui.mainFrame.postPopup()
		expiryLabel, expiryCode, seconds = host.expiryOptions[index]
		self._startUpload(path, host, expiryCode, expiryLabel, seconds)
		return True

	def _startUpload(self, path, host, expiryCode, expiryLabel, expirySeconds):
		self._uploading = True
		self._cancelEvent = _CancelToken()
		self._currentHost = host
		self._currentPath = path
		self._currentExpiryCode = expiryCode
		self._expiryLabel = expiryLabel
		self._expirySeconds = expirySeconds
		self._currentFileName = os.path.basename(path)
		gui.mainFrame.prePopup()
		self._progressDialog = UploadProgressDialog(
			gui.mainFrame,
			_("Uploading file"),
			_("Uploading {fileName}...").format(fileName=self._currentFileName),
		)
		self._progressDialog.setOnCancel(self._onProgressDialogCancelRequested)
		self._progressDialog.Show()
		self._progressDialog.SetFocus()
		# Say the phase out loud once ("Uploading song.mp3..."):
		# the gauge reports the percent natively, but nothing else
		# says the upload has started.
		ui.message(_("Uploading {fileName}...").format(fileName=self._currentFileName))
		thread = threading.Thread(target=self._uploadThread, args=(path, host, expiryCode), daemon=True)
		thread.start()

	def _onProgressDialogCancelRequested(self):
		if self._cancelEvent is not None:
			self._cancelEvent.set()

	def _uploadThread(self, path, host, expiryCode):
		try:
			link = host.upload(path, expiryCode, self._onProgress, self._cancelEvent)
		except UploadCancelledError:
			wx.CallAfter(self._onCancelled)
			return
		except Exception as e:
			log.error("Cloud Uploader: upload failed: %s" % e)
			wx.CallAfter(self._onError, str(e))
			return
		wx.CallAfter(self._onComplete, link)

	def _onProgress(self, percent):
		wx.CallAfter(self._updateProgress, percent)

	def _updateProgress(self, percent):
		if not self._progressDialog:
			return
		try:
			self._progressDialog.updateProgress(percent, _("Uploaded {percent}%").format(percent=percent))
		except RuntimeError:
			return
		# No speech here: the phase ("Uploading ...") is spoken once
		# in _startUpload, and NVDA announces the gauge's changes
		# natively, so speaking the percent would only repeat it.

	def _closeProgressDialog(self):
		if self._progressDialog:
			dlg = self._progressDialog
			self._progressDialog = None
			try:
				dlg.stopTimer()
				dlg.Hide()
			except Exception:
				pass
			gui.mainFrame.postPopup()
			wx.CallAfter(dlg.Destroy)

	def _onComplete(self, link):
		self._closeProgressDialog()
		self._uploading = False
		now = datetime.datetime.now()
		expiresAt = now + datetime.timedelta(seconds=self._expirySeconds)
		entry = {
			"fileName": self._currentFileName or "",
			"link": link,
			"expiryLabel": self._expiryLabel or "",
			"uploadedAt": now.isoformat(),
			"expiresAt": expiresAt.isoformat(),
		}
		entry["host"] = self._currentHost.key if self._currentHost else ""
		if entry["host"] == "dropbox":
			entry["dropboxPath"] = getattr(self._currentHost, "lastDropboxPath", "")
			entry["dropboxId"] = getattr(self._currentHost, "lastDropboxId", "")
		if self._currentSourceUrl:
			# Only YouTube downloads carry one - the history dialog
			# ignores unknown fields, so older entries stay readable.
			entry["sourceUrl"] = self._currentSourceUrl
			self._currentSourceUrl = None
		self._history.insert(0, entry)
		self._history = self._history[:_getMaxHistoryEntries()]
		_saveHistory(self._history)
		finishedPath = self._currentPath
		if config.conf["cloudUploader"]["autoCopyOnComplete"]:
			api.copyToClip(link, notify=False)
			ui.message(_("Upload complete, link copied to clipboard"))
			self._afterUploadCleanupAndContinue(finishedPath)
			return
		ui.message(_("Upload complete"))
		wx.CallAfter(self._showCompletionDialogThenContinue, link, entry, finishedPath)

	def _showCompletionDialogThenContinue(self, link, entry, finishedPath):
		self._showCompletionDialog(link, entry)
		self._afterUploadCleanupAndContinue(finishedPath)

	def _afterUploadCleanupAndContinue(self, finishedPath):
		if self._deleteAfterUploadFlag and finishedPath:
			try:
				if os.path.exists(finishedPath):
					os.remove(finishedPath)
			except Exception as e:
				log.error("Cloud Uploader: could not remove recording after upload: %s" % e)
		# A successful upload ends the flow: the temp zip goes too.
		self._deleteTempZip()
		if self._pendingUploadPaths:
			nextPath = self._pendingUploadPaths.pop(0)
			self._encodeRecordingThenContinue(nextPath)

	def _showCompletionDialog(self, link, entry):
		fileName = entry.get("fileName", "")
		gui.mainFrame.prePopup()
		try:
			dlg = LinkDialog(
				gui.mainFrame,
				_("File uploaded"),
				_("{fileName} uploaded - expires in {expiry}").format(fileName=fileName, expiry=self._expiryLabel),
				link,
				showDelete=True,
				onDelete=lambda: _askRemoveLink(
					gui.mainFrame,
					entry,
					lambda: self._removeEntryAfterUpload(entry),
					self._onDeletedFromServerAfterUpload,
				),
				showDeleteFromServer=_isDropboxEntry(entry),
				onDeleteFromServer=lambda: _confirmAndDeleteFromDropbox(
					gui.mainFrame, entry, self._onDeletedFromServerAfterUpload
				),
			)
			dlg.ShowModal()
			wx.CallAfter(dlg.Destroy)
		finally:
			gui.mainFrame.postPopup()

	def _onDeletedFromServerAfterUpload(self, entry):
		fileName = entry.get("fileName", "")
		if entry in self._history:
			self._history.remove(entry)
			_saveHistory(self._history)
		ui.message(_("Deleted {fileName} from Dropbox").format(fileName=fileName))

	def _removeEntryAfterUpload(self, entry):
		fileName = entry.get("fileName", "")
		if entry in self._history:
			self._history.remove(entry)
			_saveHistory(self._history)
		ui.message(_("Removed {fileName}").format(fileName=fileName))

	def _onError(self, message):
		self._closeProgressDialog()
		self._uploading = False
		gui.mainFrame.prePopup()
		try:
			dlg = UploadErrorDialog(gui.mainFrame, message, self._currentFileName)
			self._selectionDialog = dlg
			try:
				result = dlg.ShowModal()
			finally:
				dlg.Destroy()
				self._selectionDialog = None
		finally:
			gui.mainFrame.postPopup()
		if result == wx.ID_RETRY:
			if self._currentFileName:
				ui.message(
					_("Retrying upload of {fileName}...").format(fileName=self._currentFileName)
				)
			self._startUpload(
				self._currentPath, self._currentHost, self._currentExpiryCode, self._expiryLabel, self._expirySeconds
			)
		elif result == _ID_CHOOSE_ANOTHER_HOST:
			self._chooseAnotherHost()
		else:
			# The user backed out of this upload rather than retrying it -
			# don't silently continue on to any other queued file.
			self._pendingUploadPaths = []
			self._deleteAfterUploadFlag = False
			self._currentSourceUrl = None
			# The flow ends here, so the temp zip goes too. (A Retry
			# or "choose another host" above keeps it, so the file
			# is still there to retry with.)
			self._deleteTempZip()

	def _chooseAnotherHost(self):
		path = self._currentPath
		if not path:
			return
		gui.mainFrame.prePopup()
		try:
			choiceDlg = HostChoiceDialog(gui.mainFrame, ALL_HOSTS, autoCheck=True)
			self._selectionDialog = choiceDlg
			try:
				if choiceDlg.ShowModal() != wx.ID_OK:
					# Backed out of picking another host: the flow
					# ends here, so the temp zip goes too.
					self._deleteTempZip()
					return
				index = choiceDlg.GetSelection()
			finally:
				choiceDlg.Destroy()
				self._selectionDialog = None
		finally:
			gui.mainFrame.postPopup()
		if index < 0 or index >= len(ALL_HOSTS):
			return
		self._chooseExpiry(path, ALL_HOSTS[index])

	def _onCancelled(self):
		self._closeProgressDialog()
		self._uploading = False
		self._pendingUploadPaths = []
		if self._currentSourceUrl:
			# This upload came from a YouTube download: cancelling it
			# deletes the downloaded file when keeping is off.
			# Regular files and recordings carry no source URL, so
			# they are never deleted here.
			self._deleteUnkeptYouTubeDownload(self._currentPath)
		# Cancelling ends the flow: the temp zip goes too.
		self._deleteTempZip()
		self._deleteAfterUploadFlag = False
		self._currentSourceUrl = None
		ui.message(_("Upload cancelled"))

	def _showLinkHistory(self):
		self._history = _pruneExpired(self._history)
		gui.mainFrame.prePopup()
		try:
			dlg = LinkHistoryDialog(gui.mainFrame, self._history, self._onHistoryChanged)
			self._historyDialog = dlg
			dlg.ShowModal()
			self._historyDialog = None
			wx.CallAfter(dlg.Destroy)
		finally:
			gui.mainFrame.postPopup()

	def _onHistoryChanged(self, updatedHistory):
		self._history = updatedHistory
		_saveHistory(self._history)

	__gestures = {
		"kb:NVDA+alt+o": "uploadFile",
	}
