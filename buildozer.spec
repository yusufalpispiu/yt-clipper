[app]
title = YT Clipper Pro AI
package.name = ytclipperpro
package.domain = org.alpispiu
source.dir = .
source.include_exts = py,png,jpg,jpeg,webp,kv,atlas,json
version = 2.4
requirements = python33.11.6,hostpython33.11.6,kivy==2.3.0,yt-dlp,ffmpeg,openssl,certifi
orientation = portrait
fullscreen = 0

​android.permissions = INTERNET,ACCESS_NETWORK_STATE,ACCESS_WIFI_STATE,READ_EXTERNAL_STORAGE,WRITE_EXTERNAL_STORAGE,READ_MEDIA_VIDEO,READ_MEDIA_IMAGES,READ_MEDIA_AUDIO,MANAGE_EXTERNAL_STORAGE
android.api = 33
android.minapi = 24
android.ndk = 25b
android.build_tools = 33.0.2
android.accept_sdk_license = True
android.archs = arm64-v8a
android.allow_backup = True

​[buildozer]
log_level = 2
warn_on_root = 0