[app]
title = YT Clipper Pro AI
package.name = ytclipperpro
package.domain = org.alpispiu
source.dir = .
source.include_exts = py,png,jpg,jpeg,kv,atlas,json
version = 2.6
# FIX: pin yt-dlp supaya APK lama tidak tiba-tiba rusak saat YouTube berubah.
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
# FIX v2 (7 Des 2026, malam): JANGAN pakai assets/ffmpeg.
# Buildozer tidak memasukkan file tanpa ekstensi di assets/ ke APK,
# jadi verifikasi grep "assets/ffmpeg" selalu gagal dan job ditandai
# failed padahal APK sudah jadi.
# Cara yang benar (dan sudah dipakai main.py): binary FFmpeg Android
# dibungkus sebagai native lib .so, supaya p4a memasukkannya ke
# lib/arm64-v8a/libffmpeg.so di APK. main.py akan copy file itu ke
# folder private app sebagai 'ffmpeg', chmod +x, lalu TES -version.
# Yang diganti di build.yml adalah ISI binary-nya: dulu binary Linux
# (eugeneware), sekarang binary Android hasil build NDK.
android.add_libs_arm64_v8a = libs/arm64-v8a/libffmpeg.so
android.allow_backup = True
p4a.branch = release-2024.01.21

[buildozer]
log_level = 2
warn_on_root = 0
