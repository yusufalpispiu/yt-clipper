[app]
title = YT Clipper
package.name = ytclipper
package.domain = org.alpispiu
source.dir = .
source.include_exts = py,png,jpg,kv,atlas
version = 1.1
requirements = python3==3.11.6,hostpython3==3.11.6,kivy==2.3.0,yt-dlp,ffmpeg,openssl,certifi,requests,urllib3,charset-normalizer,idna
orientation = portrait
fullscreen = 0

android.permissions = INTERNET,WRITE_EXTERNAL_STORAGE,READ_EXTERNAL_STORAGE,MANAGE_EXTERNAL_STORAGE
android.api = 33
android.minapi = 24
android.ndk = 25b
android.build_tools = 33.0.2
android.accept_sdk_license = True
android.archs = arm64-v8a
android.allow_backup = True

[buildozer]
log_level = 2
warn_on_root = 0
