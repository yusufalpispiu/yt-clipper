# FIX v3 — FFmpeg di HP (8 Des 2026)

Patch lokal di `~/workspace/yt-clipper-fix/`. **BELUM di-push ke GitHub** —
file ini dan patch di bawah masih menunggu Yusuf setuju sebelum di-push / PR.

## Masalah yang diperbaiki

1. **APK terpasang tetap "FFmpeg Belum Terdeteksi"** padahal GitHub main
   sudah v2.6 dan CI "success". Dugaan utama: `resolve_ffmpeg_binary()`
   selalu **copy** `libffmpeg.so` dari `nativeLibraryDir` ke
   `files/ffmpeg_bin/ffmpeg` lalu mengeksekusi dari sana. Di Android 10+
   (target API 33) eksekusi dari folder data app yang bisa ditulis sering
   diblokir SELinux / `noexec`, padahal lib di `nativeLibraryDir` sudah
   executable (diekstrak dari APK). Jadi tes gagal bukan karena binary
   rusak, tapi karena lokasi eksekusinya yang dilarang.
2. **Tidak ada diagnosa.** Kalau resolve gagal, tidak ada yang tercatat:
   tidak ketahuan apakah lib tidak ada di APK, ukurannya 0, copy gagal,
   atau `-version` ditolak. Semua cuma jadi "Belum Terdeteksi".
3. **CI "success" menipu.** Langkah Verify di `build.yml` v2 hanya
   warning-only, jadi APK tanpa `libffmpeg.so` tetap lolos dan di-upload.
4. **720p diam-diam jadi 360p.** Kalau FFmpeg tidak ada, `run_ytdlp()`
   pakai format file tunggal `b[ext=mp4]/b` — di YouTube itu maksimal
   360p — tapi UI tetap menampilkan pilihan 720p dan nama file `[720P]`,
   tanpa peringatan apa pun.

## Yang berubah

### `main.py` — deteksi FFmpeg (`_diag_log`, `_ffmpeg_works`, `_install_ffmpeg_candidate`, `resolve_ffmpeg_binary`)

- **Direct exec dulu, copy belakangan.** `resolve_ffmpeg_binary()`
  sekarang mencoba menjalankan `nativeLibraryDir/libffmpeg.so`
  **langsung** (`[cand, '-version']`). Kalau lolos, path itu langsung
  dipakai sebagai `FFMPEG_BIN` (tanpa copy). Baru kalau direct exec
  gagal, dicoba jalur lama: copy ke `files/ffmpeg_bin/ffmpeg` + tes.
- **Log diagnosa** `Download/YTClipper/ytclipper_ffmpeg_diag.log`
  (ditulis best-effort, tidak pernah crash aplikasi). Isinya:
  `nativeLibraryDir` + isi foldernya (nama file + ukuran),
  tiap kandidat yang dicoba (ada/tidak, ukuran), hasil tiap tes
  `-version` (returncode, stdout/stderr 200 karakter pertama,
  jenis exception), error copy, dan hasil `imageio_ffmpeg` /
  `shutil.which('ffmpeg')`.
- `_ffmpeg_works()` dan `_install_ffmpeg_candidate()` sekarang
  mencatat hasil / kegagalannya ke log itu, bukan diam-diam `False`.

### `main.py` — peringatan 720p (`run_ytdlp`)

- Kalau `FFMPEG_BIN` kosong dan user pilih **720p / 1080p**, sebelum
  download dimulai aplikasi menampilkan:
  > "FFmpeg tidak terdeteksi — 720p butuh FFmpeg untuk gabung
  > video+audio. Download akan turun ke 360p file tunggal."
- **Nama file jujur:** setelah download, kalau tinggi video yang
  benar-benar didapat (`src_h`) beda dari yang dipilih, tag nama file
  diubah ke tinggi asli — mis. `[360P]`, bukan `[720P]`. Pesan selesai
  sudah memakai `actual_res_label` (lebar × tinggi asli), jadi tidak
  pernah dilabel 720p kalau nyatanya 360p.

### `.github/workflows/build.yml` — Verify jadi HARD FAIL

- Langkah "Verify INTERNET Permission & FFmpeg Android Binary Inside
  APK" sekarang **menggagalkan job (exit 1)** kalau
  `lib/arm64-v8a/libffmpeg.so` TIDAK ada di APK, dan mencetak daftar
  entri `lib/` dari `unzip -l` supaya kelihatan apa yang sebenarnya
  masuk APK. Kalau lib tidak ada, tidak ada APK yang di-upload.
- Cek permission INTERNET tetap warning-only (tidak menggagalkan job).

## Verifikasi lokal (8 Des 2026, 07:25 WIB)

- `python3 -m py_compile main.py` → **PASS**
- `build.yml` YAML parse → **PASS**
- Uji fungsi (potongan main.py sampai baris 208, tanpa Kivy):
  `FFMPEG_BIN = /usr/bin/ffmpeg`, `_ffmpeg_works('/usr/bin/ffmpeg')
  = True`, `/bin/false = False`, path tidak ada `= False`, dan
  `ytclipper_ffmpeg_diag.log` terisi lengkap (resolve, kandidat,
  returncode, output). Log uji di VM sudah dihapus lagi.
- **Belum** dites di HP Android asli — itu justru langkah berikutnya.

## Yang Yusuf perlu lakukan selanjutnya

1. **Setuju push patch ini** (Kay yang push ke GitHub, branch baru +
   PR — atau langsung ke `main` kalau Yusuf mau).
2. **Perlu diingat:** file `.github/workflows/build.yml` TIDAK bisa
   di-push via GitHub App (403, GitHub blokir app mengubah workflow,
   sama seperti v2). Yusuf harus update file itu manual di GitHub web,
   atau Kay pandu langkahnya.
3. Tunggu CI selesai. **Kalau CI merah di langkah Verify, itu BAGUS**
   — artinya lib memang tidak masuk APK dan penyebabnya ketahuan,
   bukan lagi "success" palsu. Jangan install APK dari run yang gagal
   Verify.
4. Kalau CI hijau, install APK baru dari artifact
   `YT-Clipper-Pro-AI-APK`, buka aplikasi sekali (supaya resolve jalan
   dan log diagnosa tertulis), lalu cek status:
   - Kalau jadi **"Siap (FFmpeg Aktif)"** → 720p sudah bisa, selesai.
   - Kalau masih **"Siap (FFmpeg Belum Terdeteksi)"** → kirim file
     **`Download/YTClipper/ytclipper_ffmpeg_diag.log`** ke Kay.
     Dari log itu ketahuan penyebab pastinya (lib tidak ada di APK?
     ukuran 0? exec ditolak SELinux? copy gagal?), dan perbaikan
     berikutnya bisa tepat sasaran, bukan tebak-tebakan lagi.

## File yang diubah (v3)

- `main.py` — `_diag_path()`, `_diag_log()`, `_ffmpeg_works()`,
  `_install_ffmpeg_candidate()`, `resolve_ffmpeg_binary()`,
  peringatan 720p + tag nama file jujur di `run_ytdlp()`
- `.github/workflows/build.yml` — Verify libffmpeg.so jadi hard fail
- `README_FIX_V3.md` — file ini (baru)
