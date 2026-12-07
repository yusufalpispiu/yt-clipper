[app]
title = YT Clipper Pro AI
package.name = ytclipperpro
package.domain = org.alpispiu
source.dir = .
source.include_exts = py,png,jpg,jpeg,kv,atlas,json
version = 2.5
requirements = python3,kivy==2.3.0,yt-dlp,openssl,certifi
orientation = portrait
fullscreen = 0

android.permissions = INTERNET,ACCESS_NETWORK_STATE,READ_EXTERNAL_STORAGE,WRITE_EXTERNAL_STORAGE
android.api = 33
android.minapi = 24
android.ndk = 25b
android.build_tools = 34.0.0
android.accept_sdk_license = True
android.archs = arm64-v8a
android.add_libs_arm64_v8a = libs/arm64-v8a/libffmpeg.so
android.allow_backup = True
p4a.branch = release-2024.01.21

[buildozer]
log_level = 2
warn_on_root = 0
