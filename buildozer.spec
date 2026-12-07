[app]
title = YT Clipper Pro AI
package.name = ytclipperpro
package.domain = org.alpispiu
source.dir = .
source.include_exts = py,png,jpg,jpeg,webp,kv,atlas,json
version = 2.2
requirements = python33.11.6,hostpython33.11.6,kivy==2.3.0,yt-dlp,ffmpeg,openssl,certifi
orientation = portrait
fullscreen = 0

​android.permissions = android.permission.INTERNET,android.permission.ACCESS_NETWORK_STATE,android.permission.READ_EXTERNAL_STORAGE,android.permission.WRITE_EXTERNAL_STORAGE,android.permission.READ_MEDIA_VIDEO,android.permission.READ_MEDIA_IMAGES,android.permission.READ_MEDIA_AUDIO,android.permission.MANAGE_EXTERNAL_STORAGE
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
