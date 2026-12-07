[app]
title = YT Clipper Pro AI
package.name = ytclipperpro
package.domain = org.alpispiu
source.dir = .
source.include_exts = py,png,jpg,jpeg,kv,atlas,json
version = 2.6
# FIX: pin yt-dlp supaya APK lama tidak tiba-tiba rusak saat YouTube berubah.
# Update angka ini tiap beberapa bulan ke rilis yt-dlp terbaru.
requirements = python3,kivy==2.3.0,yt-dlp>=2025.11.12,openssl,certifi
orientation = portrait
fullscreen = 0

android.permissions = INTERNET,ACCESS_NETWORK_STATE,READ_EXTERNAL_STORAGE,WRITE_EXTERNAL_STORAGE,READ_MEDIA_VIDEO,READ_MEDIA_AUDIO,READ_MEDIA_IMAGES
android.api = 33
android.minapi = 24
android.ndk = 25b
android.build_tools = 34.0.0
android.accept_sdk_license = True
android.archs = arm64-v8a
# FIX: JANGAN pakai android.add_libs_arm64_v8a = libs/.../libffmpeg.so
# untuk binary Linux (eugeneware ffmpeg-linux-arm64). Itu binary Linux,
# bukan Android — di HP tidak bisa dieksekusi, yt-dlp akan abort dengan
# 'ffmpeg is not installed', dan render FFmpeg akan force close.
# FFmpeg Android yang benar DIBANGUN DARI SOURCE dengan NDK di build.yml
# (lihat .github/workflows/build.yml) dan disimpan sebagai assets/ffmpeg.
# main.py akan copy + chmod +x + TES '-version' sebelum dipakai.
android.add_assets = assets/ffmpeg
android.allow_backup = True
p4a.branch = release-2024.01.21

[buildozer]
log_level = 2
warn_on_root = 0
