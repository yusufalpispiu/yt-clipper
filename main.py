import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time

if sys.stdout is None:
    sys.stdout = open(os.devnull, 'w')
if sys.stderr is None:
    sys.stderr = open(os.devnull, 'w')

try:
    import certifi
    os.environ.setdefault('SSL_CERT_FILE', certifi.where())
    os.environ.setdefault('REQUESTS_CA_BUNDLE', certifi.where())
except Exception:
    pass


def get_android_exec_dir():
    try:
        from jnius import autoclass
        PythonActivity = autoclass('org.kivy.android.PythonActivity')
        ctx = PythonActivity.mActivity
        if ctx:
            files_dir = ctx.getFilesDir().getAbsolutePath()
            exec_dir = os.path.join(files_dir, 'ffmpeg_bin')
            os.makedirs(exec_dir, exist_ok=True)
            return exec_dir
    except Exception:
        pass
    home_dir = os.path.expanduser('~/.ytclipper_bin')
    os.makedirs(home_dir, exist_ok=True)
    return home_dir


def _diag_path():
    """Path file log diagnosa FFmpeg (v3). Selalu best-effort, tidak
    pernah raise — kalau tidak bisa ditulis, diagnosa dilewati diam-diam."""
    for base in (
        '/storage/emulated/0/Download/YTClipper',
        os.path.join(os.path.expanduser('~'), 'Downloads', 'YTClipper'),
    ):
        try:
            os.makedirs(base, exist_ok=True)
            return os.path.join(base, 'ytclipper_ffmpeg_diag.log')
        except Exception:
            continue
    return os.path.join(os.path.expanduser('~'), 'ytclipper_ffmpeg_diag.log')


def _diag_log(msg):
    """Tulis satu baris diagnosa ke ytclipper_ffmpeg_diag.log.
    Dipakai saat resolve FFmpeg gagal, supaya di HP Yusuf bisa dibaca
    KENAPA gagal, bukan cuma 'Belum Terdeteksi'."""
    try:
        line = time.strftime('%Y-%m-%d %H:%M:%S') + ' ' + str(msg) + '\n'
        with open(_diag_path(), 'a', encoding='utf-8', errors='ignore') as f:
            f.write(line)
    except Exception:
        pass


def _ffmpeg_works(path):
    """Tes nyata: binary harus bisa jalan dan keluar 'ffmpeg version'.
    Cek file-ada saja TIDAK cukup — binary Linux di Android akan gagal
    di sini, dan itu penyebab error yt-dlp:
    'ffmpeg is not installed. aborting'.
    FIX v3: tiap hasil tes dicatat ke log diagnosa (returncode,
    stdout/stderr 200 karakter pertama, dan exception)."""
    if not path or not os.path.isfile(path):
        _diag_log('TEST FAIL not-a-file: %s' % (path,))
        return False
    try:
        proc = subprocess.run(
            [path, '-version'],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=6
        )
        out = (proc.stdout + proc.stderr).decode('utf-8', errors='ignore')
        ok = proc.returncode == 0 and 'ffmpeg version' in out.lower()
        _diag_log('TEST %s: %s rc=%s out=%r' % ('OK' if ok else 'FAIL', path, proc.returncode, out[:200]))
        return ok
    except Exception as e:
        _diag_log('TEST EXC: %s %s: %s' % (path, type(e).__name__, e))
        return False


def _install_ffmpeg_candidate(src, exec_dir):
    """Copy binary ke folder private app sebagai 'ffmpeg', chmod +x,
    lalu TES jalan atau tidak. Return path kalau lolos, else None.
    FIX v3: copy gagal / tes gagal dicatat ke log diagnosa. Perhatian:
    eksekusi dari folder data app yang bisa ditulis sering diblokir
    SELinux/noexec di Android 10+, jadi gagal di sini belum tentu
    berarti binary-nya rusak — lihat juga hasil DIRECT exec di log."""
    dest = os.path.join(exec_dir, 'ffmpeg')
    try:
        if os.path.lexists(dest):
            os.remove(dest)
        shutil.copy2(src, dest)
        os.chmod(dest, 0o755)
        _diag_log('COPY OK: %s (%s B) -> %s' % (src, os.path.getsize(src), dest))
        if _ffmpeg_works(dest):
            os.environ['PATH'] = exec_dir + os.pathsep + os.environ.get('PATH', '')
            return dest
        _diag_log('COPY-TEST FAIL: %s (exec dari files/ mungkin diblokir SELinux/noexec)' % (dest,))
    except Exception as e:
        _diag_log('COPY EXC: %s -> %s %s: %s' % (src, dest, type(e).__name__, e))
    try:
        if os.path.lexists(dest):
            os.remove(dest)
    except Exception:
        pass
    return None


def resolve_ffmpeg_binary():
    """FIX v3:
    1. Coba eksekusi libffmpeg.so LANGSUNG dari nativeLibraryDir dulu
       (tanpa copy). Di Android 10+ (target API 33) eksekusi dari folder
       data app yang bisa ditulis (files/ffmpeg_bin/) sering diblokir
       SELinux/noexec, padahal lib di nativeLibraryDir sudah executable
       (diekstrak dari APK). Copy dulu = justru yang bikin tes gagal.
    2. Kalau direct exec gagal, baru coba copy ke files/ffmpeg_bin/
       seperti dulu (fallback).
    3. Semua langkah dicatat ke ytclipper_ffmpeg_diag.log, supaya kalau
       tetap 'Belum Terdeteksi', log-nya bisa dibaca dan ketahuan
       penyebab pastinya (lib tidak ada di APK? ukuran 0? exec ditolak?)."""
    _diag_log('=== resolve_ffmpeg_binary() mulai ===')
    exec_dir = get_android_exec_dir()
    _diag_log('exec_dir: %s' % (exec_dir,))

    # 1. Android: nativeLibraryDir/libffmpeg.so
    try:
        from jnius import autoclass
        PythonActivity = autoclass('org.kivy.android.PythonActivity')
        ctx = PythonActivity.mActivity
        if ctx:
            native_dir = ctx.getApplicationInfo().nativeLibraryDir
            _diag_log('nativeLibraryDir: %s' % (native_dir,))
            if native_dir:
                try:
                    listing = [(n, os.path.getsize(os.path.join(native_dir, n)))
                               for n in sorted(os.listdir(native_dir))]
                    _diag_log('nativeLibraryDir isi: %s' % (listing,))
                except Exception as e:
                    _diag_log('listdir nativeLibraryDir EXC %s: %s' % (type(e).__name__, e))
                for n_name in ('libffmpeg.so', 'ffmpeg'):
                    cand = os.path.join(native_dir, n_name)
                    exists = os.path.isfile(cand)
                    size = os.path.getsize(cand) if exists else 0
                    _diag_log('kandidat %s ada=%s size=%s' % (cand, exists, size))
                    if exists and size > 1000000:
                        # 1a. Direct exec dulu — tanpa copy.
                        if _ffmpeg_works(cand):
                            _diag_log('DIRECT OK: %s (dipakai langsung, tanpa copy)' % (cand,))
                            os.environ['PATH'] = native_dir + os.pathsep + os.environ.get('PATH', '')
                            # FIX v7: supaya yt-dlp juga menemukan ffmpeg
                            # lewat PATH (cadangan kalau ContextVar v4 tidak
                            # terlihat di thread lain): symlink 'ffmpeg' ->
                            # binary ini di exec_dir, lalu exec_dir di-PATH.
                            # (PATH saja tidak cukup selama namanya
                            # libffmpeg.so — which('ffmpeg') butuh nama
                            # persis 'ffmpeg'.) Symlink dibuat ulang tiap
                            # kali supaya tidak basi kalau nativeLibraryDir
                            # berubah setelah update aplikasi. Dieksekusi
                            # lewat symlink tetap menjalankan target di
                            # nativeLibraryDir (boleh exec), bukan filenya.
                            try:
                                _ff_link = os.path.join(exec_dir, 'ffmpeg')
                                if os.path.islink(_ff_link) or os.path.exists(_ff_link):
                                    os.remove(_ff_link)
                                os.symlink(cand, _ff_link)
                                if exec_dir not in os.environ.get('PATH', '').split(os.pathsep):
                                    os.environ['PATH'] = exec_dir + os.pathsep + os.environ.get('PATH', '')
                                _diag_log('v7 symlink ffmpeg: %s -> %s' % (_ff_link, cand))
                            except Exception as _e:
                                _diag_log('v7 symlink ffmpeg gagal: %r' % (_e,))
                            return cand
                        _diag_log('DIRECT FAIL: %s — coba copy ke %s' % (cand, exec_dir))
                        # 1b. Fallback: copy + tes (cara lama).
                        got = _install_ffmpeg_candidate(cand, exec_dir)
                        if got:
                            return got
            else:
                _diag_log('nativeLibraryDir kosong/None')
        else:
            _diag_log('PythonActivity.mActivity None')
    except Exception as e:
        _diag_log('nativeLibraryDir EXC %s: %s' % (type(e).__name__, e))

    # 2. Desktop / Fallback paths — copy + TES juga
    app_dir = os.path.dirname(os.path.abspath(__file__))
    for src in (
        os.path.join(app_dir, 'ffmpeg_arm64.bin'),
        os.path.join(app_dir, 'bin', 'ffmpeg'),
        os.path.join(app_dir, 'ffmpeg'),
        os.path.join(app_dir, 'assets', 'ffmpeg'),
    ):
        exists = os.path.isfile(src)
        size = os.path.getsize(src) if exists else 0
        _diag_log('fallback kandidat %s ada=%s size=%s' % (src, exists, size))
        if exists and size > 1000000:
            got = _install_ffmpeg_candidate(src, exec_dir)
            if got:
                return got

    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        _diag_log('imageio_ffmpeg exe: %s' % (exe,))
        if exe and os.path.isfile(exe) and _ffmpeg_works(exe):
            os.environ['PATH'] = os.path.dirname(exe) + os.pathsep + os.environ.get('PATH', '')
            return exe
    except Exception as e:
        _diag_log('imageio_ffmpeg EXC %s: %s' % (type(e).__name__, e))

    found = shutil.which('ffmpeg')
    _diag_log('shutil.which(ffmpeg): %s' % (found,))
    if found and _ffmpeg_works(found):
        return found

    _diag_log('resolve_ffmpeg_binary() GAGAL — tidak ada kandidat yang bisa dieksekusi')
    return None


FFMPEG_BIN = resolve_ffmpeg_binary()

from kivy.app import App
from kivy.clock import Clock
from kivy.core.clipboard import Clipboard
from kivy.core.text import Label as CoreLabel
from kivy.core.window import Window
from kivy.graphics import Color, RoundedRectangle
from kivy.metrics import dp
from kivy.storage.jsonstore import JsonStore
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.progressbar import ProgressBar
from kivy.uix.scrollview import ScrollView
from kivy.uix.spinner import Spinner
from kivy.uix.textinput import TextInput
from kivy.utils import platform
import yt_dlp
from yt_dlp.networking import Request as YdlRequest
from yt_dlp.utils import download_range_func

Window.clearcolor = (0.06, 0.06, 0.08, 1)


class LiveLogger:
    def __init__(self, cb):
        self.cb = cb

    def debug(self, msg):
        if '[download]' in msg or '[Merger]' in msg or 'ffmpeg' in msg.lower():
            clean = re.sub(r'\x1b\[[0-9;]*m', '', msg).strip()
            if clean:
                self.cb(clean[:65])

    def info(self, msg):
        clean = re.sub(r'\x1b\[[0-9;]*m', '', msg).strip()
        if clean:
            self.cb(clean[:65])

    def warning(self, msg):
        pass

    def error(self, msg):
        clean = re.sub(r'\x1b\[[0-9;]*m', '', msg).strip()
        if clean:
            self.cb(f'Error: {clean[:65]}')


class ModernCard(BoxLayout):
    def __init__(self, bg_color=(0.11, 0.11, 0.14, 1), **kwargs):
        super().__init__(**kwargs)
        self.orientation = 'vertical'
        self.padding = [dp(15), dp(14), dp(15), dp(14)]
        self.spacing = dp(10)
        self.size_hint_y = None
        self.bind(minimum_height=self.setter('height'))
        with self.canvas.before:
            Color(*bg_color)
            self.rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(14)])
        self.bind(pos=self.update_gfx, size=self.update_gfx)

    def update_gfx(self, *args):
        self.rect.pos = self.pos
        self.rect.size = self.size


class RoundedButton(Button):
    def __init__(self, btn_color=(0.88, 0.16, 0.22, 1), radius=11, **kwargs):
        super().__init__(**kwargs)
        self.background_normal = ''
        self.background_down = ''
        self.background_color = (0, 0, 0, 0)
        self.radius = dp(radius)
        with self.canvas.before:
            self.color_inst = Color(*btn_color)
            self.rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[self.radius])
        self.bind(pos=self.update_rect, size=self.update_rect)

    def set_color(self, new_color):
        self.color_inst.rgba = new_color

    def update_rect(self, *args):
        self.rect.pos = self.pos
        self.rect.size = self.size


class StyledInput(TextInput):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.background_normal = ''
        self.background_active = ''
        self.background_color = (0.16, 0.16, 0.21, 1)
        self.foreground_color = (0.96, 0.96, 0.98, 1)
        self.hint_text_color = (0.50, 0.50, 0.58, 1)
        self.cursor_color = (0.92, 0.20, 0.25, 1)
        self.font_size = '14sp'
        self.multiline = False
        self.size_hint_y = None
        self.height = dp(48)
        self.padding = [dp(13), dp(14), dp(13), dp(10)]


class YTClipperProAI(App):
    def build(self):
        global FFMPEG_BIN
        if not FFMPEG_BIN:
            FFMPEG_BIN = resolve_ffmpeg_binary()

        self.source_type = 'youtube'
        self.local_video_path = ''
        self.local_srt_path = ''
        self.cached_local_sub_cues = []
        self.cached_local_video_for_cues = ''

        self.current_mode = 'manual'
        self.selected_format = '720p'
        self.selected_ratio = 'asli'
        self.selected_sub_style = 'none'
        self.selected_wm_mode = 'none'
        self.selected_wm_pos = 'top_right'
        self.wm_logo_path = ''
        self._ffmpeg_ass_supported = None
        self._ffmpeg_drawtext_supported = None
        self.is_busy = False
        self.format_buttons = {}
        self.ratio_buttons = {}
        self.wm_mode_buttons = {}
        self.wm_pos_buttons = {}

        data_dir = self.user_data_dir if hasattr(self, 'user_data_dir') else '.'
        os.makedirs(data_dir, exist_ok=True)
        self.store = JsonStore(os.path.join(data_dir, 'ytclipper_settings.json'))

        if self.store.exists('watermark'):
            wm_data = self.store.get('watermark')
            self.selected_wm_mode = wm_data.get('mode', 'none')
            self.selected_wm_pos = wm_data.get('pos', 'top_right')
            self.wm_logo_path = wm_data.get('logo_path', '')
            saved_wm_text = wm_data.get('text', '')
        else:
            saved_wm_text = ''

        # --- FIX v8: UI 3 tab (Klip / Gaya / Proses), minimalis. ---
        # Layout lama satu ScrollView panjang; sekarang tiap tab punya
        # ScrollView sendiri. Semua widget/kontrol lama tetap dibuat sama
        # persis (nama atribut & callback tidak berubah) — hanya induk
        # tiap kartu yang dipindah ke tab yang sesuai.
        self._cancel_event = threading.Event()
        self._ffmpeg_proc = None
        self._render_fail_stderrs = []
        self.current_tab = 'klip'

        root = BoxLayout(
            orientation='vertical',
            padding=[dp(12), dp(10), dp(12), dp(12)],
            spacing=dp(10)
        )

        # --- HEADER (minimalis, kecil, satu aksen merah) ---
        header = BoxLayout(orientation='vertical', size_hint_y=None, height=dp(44), spacing=dp(1))
        top_row = BoxLayout(orientation='horizontal', size_hint_y=None, height=dp(26))
        title_lbl = Label(
            text='[b][color=#ff3344]YT[/color] CLIPPER PRO[/b]',
            markup=True,
            font_size='17sp',
            halign='left',
            valign='middle'
        )
        title_lbl.bind(size=title_lbl.setter('text_size'))

        self.model_badge = Label(
            text='GEMINI 2.5 FLASH',
            font_size='10sp',
            bold=True,
            color=(0.60, 0.62, 0.68, 1),
            size_hint_x=None,
            width=dp(135),
            halign='right',
            valign='middle'
        )
        self.model_badge.bind(size=self.model_badge.setter('text_size'))
        top_row.add_widget(title_lbl)
        top_row.add_widget(self.model_badge)

        sub_lbl = Label(
            text='Unduh YouTube & Edit Video Lokal AI',
            font_size='11sp',
            color=(0.60, 0.62, 0.68, 1),
            size_hint_y=None,
            height=dp(16),
            halign='left',
            valign='middle'
        )
        sub_lbl.bind(size=sub_lbl.setter('text_size'))
        header.add_widget(top_row)
        header.add_widget(sub_lbl)
        root.add_widget(header)

        # --- BAR TAB (Klip / Gaya / Proses) ---
        tab_bar = GridLayout(cols=3, spacing=dp(6), size_hint_y=None, height=dp(40))
        self.nav_klip_btn = RoundedButton(text='KLIP', font_size='12.5sp', bold=True, btn_color=(0.90, 0.15, 0.22, 1), radius=10)
        self.nav_klip_btn.bind(on_press=lambda inst: self.switch_tab('klip'))
        self.nav_gaya_btn = RoundedButton(text='GAYA', font_size='12.5sp', bold=True, btn_color=(0.17, 0.18, 0.23, 1), radius=10)
        self.nav_gaya_btn.bind(on_press=lambda inst: self.switch_tab('gaya'))
        self.nav_proses_btn = RoundedButton(text='PROSES', font_size='12.5sp', bold=True, btn_color=(0.17, 0.18, 0.23, 1), radius=10)
        self.nav_proses_btn.bind(on_press=lambda inst: self.switch_tab('proses'))
        tab_bar.add_widget(self.nav_klip_btn)
        tab_bar.add_widget(self.nav_gaya_btn)
        tab_bar.add_widget(self.nav_proses_btn)
        root.add_widget(tab_bar)

        # --- KONTEN TAB (hanya tab aktif yang ditampilkan) ---
        self.tab_content = BoxLayout(orientation='vertical')
        root.add_widget(self.tab_content)

        # Tab Klip — pakai nama main_box supaya kode lama tetap jalan.
        self.scroll_klip = ScrollView(do_scroll_x=False)
        self.main_box = BoxLayout(
            orientation='vertical',
            padding=[dp(3), dp(2), dp(3), dp(10)],
            spacing=dp(13),
            size_hint_y=None
        )
        self.main_box.bind(minimum_height=self.main_box.setter('height'))
        self.scroll_klip.add_widget(self.main_box)

        # Tab Gaya
        self.scroll_gaya = ScrollView(do_scroll_x=False)
        self.tab_gaya_box = BoxLayout(
            orientation='vertical',
            padding=[dp(3), dp(2), dp(3), dp(10)],
            spacing=dp(13),
            size_hint_y=None
        )
        self.tab_gaya_box.bind(minimum_height=self.tab_gaya_box.setter('height'))
        self.scroll_gaya.add_widget(self.tab_gaya_box)

        # Tab Proses
        self.scroll_proses = ScrollView(do_scroll_x=False)
        self.tab_proses_box = BoxLayout(
            orientation='vertical',
            padding=[dp(3), dp(2), dp(3), dp(10)],
            spacing=dp(13),
            size_hint_y=None
        )
        self.tab_proses_box.bind(minimum_height=self.tab_proses_box.setter('height'))
        self.scroll_proses.add_widget(self.tab_proses_box)

        self.tab_content.add_widget(self.scroll_klip)

        # --- CARD 1: SUMBER VIDEO (LINK YOUTUBE ATAU FILE LOKAL) ---
        card_src = ModernCard()
        src_top = BoxLayout(orientation='horizontal', size_hint_y=None, height=dp(20))
        src_top.add_widget(self.make_lbl('[b]SUMBER VIDEO[/b]', 11.5, (0.75, 0.77, 0.82, 1), 20, True))
        self.src_badge_lbl = Label(
            text='LINK YOUTUBE',
            font_size='10sp',
            bold=True,
            color=(1.0, 0.42, 0.45, 1),
            size_hint_x=None,
            width=dp(105),
            halign='right',
            valign='middle'
        )
        self.src_badge_lbl.bind(size=self.src_badge_lbl.setter('text_size'))
        src_top.add_widget(self.src_badge_lbl)
        card_src.add_widget(src_top)

        src_switch_grid = GridLayout(cols=2, spacing=dp(8), size_hint_y=None, height=dp(38))
        self.btn_src_yt = RoundedButton(text='LINK YOUTUBE', font_size='11.5sp', bold=True, btn_color=(0.88, 0.16, 0.22, 1), radius=10)
        self.btn_src_yt.bind(on_press=lambda inst: self.switch_source_type('youtube'))

        self.btn_src_local = RoundedButton(text='VIDEO LOKAL (HP/PC)', font_size='11.5sp', bold=True, btn_color=(0.17, 0.18, 0.23, 1), radius=10)
        self.btn_src_local.bind(on_press=lambda inst: self.switch_source_type('local'))

        src_switch_grid.add_widget(self.btn_src_yt)
        src_switch_grid.add_widget(self.btn_src_local)
        card_src.add_widget(src_switch_grid)

        self.src_input_container = BoxLayout(orientation='vertical', size_hint_y=None)
        self.src_input_container.bind(minimum_height=self.src_input_container.setter('height'))

        # Sub-panel Link YouTube
        self.box_src_yt = BoxLayout(orientation='vertical', spacing=dp(8), size_hint_y=None)
        self.box_src_yt.bind(minimum_height=self.box_src_yt.setter('height'))
        self.url_input = StyledInput(hint_text='https://youtu.be/...')
        self.box_src_yt.add_widget(self.url_input)

        btn_row = BoxLayout(orientation='horizontal', spacing=dp(10), size_hint_y=None, height=dp(42))
        btn_paste = RoundedButton(text='TEMPEL LINK', font_size='12.5sp', bold=True, btn_color=(0.20, 0.22, 0.28, 1), radius=10)
        btn_paste.bind(on_press=self.paste_url)
        btn_clear = RoundedButton(text='HAPUS', font_size='12.5sp', bold=True, btn_color=(0.18, 0.18, 0.22, 1), radius=10, size_hint_x=0.45)
        btn_clear.bind(on_press=self.clear_inputs)
        btn_row.add_widget(btn_paste)
        btn_row.add_widget(btn_clear)
        self.box_src_yt.add_widget(btn_row)

        # Sub-panel Video Lokal
        self.box_src_local = BoxLayout(orientation='vertical', spacing=dp(8), size_hint_y=None)
        self.box_src_local.bind(minimum_height=self.box_src_local.setter('height'))
        self.local_file_lbl = Label(
            text='Belum ada file video lokal dipilih (MP4/MKV/MOV).',
            font_size='11.5sp',
            color=(0.75, 0.78, 0.85, 1),
            size_hint_y=None,
            height=dp(36),
            halign='left',
            valign='middle'
        )
        self.local_file_lbl.bind(size=self.local_file_lbl.setter('text_size'))
        self.box_src_local.add_widget(self.local_file_lbl)

        local_btn_row = BoxLayout(orientation='horizontal', spacing=dp(8), size_hint_y=None, height=dp(42))
        btn_pick_vid = RoundedButton(text='PILIH VIDEO DARI GALERI / FOLDER', font_size='11.5sp', bold=True, btn_color=(0.20, 0.22, 0.28, 1), radius=10)
        btn_pick_vid.bind(on_press=self.open_local_video_picker)
        btn_clear_local = RoundedButton(text='RESET', font_size='11.5sp', bold=True, btn_color=(0.18, 0.18, 0.22, 1), radius=10, size_hint_x=0.35)
        btn_clear_local.bind(on_press=self.clear_inputs)
        local_btn_row.add_widget(btn_pick_vid)
        local_btn_row.add_widget(btn_clear_local)
        self.box_src_local.add_widget(local_btn_row)

        self.src_input_container.add_widget(self.box_src_yt)
        card_src.add_widget(self.src_input_container)
        self.main_box.add_widget(card_src)

        # --- MODE SWITCHER (2 TABS: MANUAL VS AI) ---
        card_tabs = ModernCard(bg_color=(0.09, 0.09, 0.12, 1))
        card_tabs.padding = [dp(6), dp(6), dp(6), dp(6)]
        tab_grid = GridLayout(cols=2, spacing=dp(6), size_hint_y=None, height=dp(42))
        self.tab_manual_btn = RoundedButton(text='MANUAL / FULL', font_size='12sp', bold=True, btn_color=(0.90, 0.15, 0.22, 1), radius=10)
        self.tab_manual_btn.bind(on_press=lambda inst: self.switch_mode('manual'))

        self.tab_ai_btn = RoundedButton(text='AI OTOMATIS', font_size='12sp', bold=True, btn_color=(0.14, 0.14, 0.19, 1), radius=10)
        self.tab_ai_btn.bind(on_press=lambda inst: self.switch_mode('ai'))

        tab_grid.add_widget(self.tab_manual_btn)
        tab_grid.add_widget(self.tab_ai_btn)
        card_tabs.add_widget(tab_grid)
        self.main_box.add_widget(card_tabs)

        # --- CONTAINER DINAMIS (MANUAL VS AI) ---
        self.mode_container = BoxLayout(orientation='vertical', size_hint_y=None)
        self.mode_container.bind(minimum_height=self.mode_container.setter('height'))

        # PANEL MANUAL
        self.panel_manual = ModernCard()
        header_manual = BoxLayout(orientation='horizontal', size_hint_y=None, height=dp(20))
        header_manual.add_widget(self.make_lbl('[b]POTONG DURASI (OPSIONAL)[/b]', 11.5, (0.75, 0.77, 0.82, 1), 20, True))
        self.ai_prefill_lbl = Label(text='', font_size='10.5sp', bold=True, color=(0.60, 0.62, 0.68, 1), size_hint_x=None, width=dp(95), halign='right')
        self.ai_prefill_lbl.bind(size=self.ai_prefill_lbl.setter('text_size'))
        header_manual.add_widget(self.ai_prefill_lbl)
        self.panel_manual.add_widget(header_manual)

        time_grid = GridLayout(cols=2, spacing=dp(12), size_hint_y=None, height=dp(72))
        start_col = BoxLayout(orientation='vertical', spacing=dp(4))
        start_col.add_widget(self.make_lbl('Mulai (MM:SS)', 11.5, (0.60, 0.62, 0.68, 1), 18))
        self.start_input = StyledInput(hint_text='00:00')
        start_col.add_widget(self.start_input)

        end_col = BoxLayout(orientation='vertical', spacing=dp(4))
        end_col.add_widget(self.make_lbl('Selesai (MM:SS)', 11.5, (0.60, 0.62, 0.68, 1), 18))
        self.end_input = StyledInput(hint_text='01:30')
        end_col.add_widget(self.end_input)

        time_grid.add_widget(start_col)
        time_grid.add_widget(end_col)
        self.panel_manual.add_widget(time_grid)
        self.panel_manual.add_widget(self.make_lbl('Hanya segmen menit yang dipilih saja yang diunduh (hemat kuota).', 11, (0.52, 0.54, 0.60, 1), 18))

        # PANEL AI OTOMATIS
        self.panel_ai = ModernCard(bg_color=(0.12, 0.11, 0.16, 1))
        ai_top = BoxLayout(orientation='horizontal', size_hint_y=None, height=dp(20))
        ai_top.add_widget(self.make_lbl('[b]OTAK AI • VIRAL & SUBTITLE[/b]', 11.5, (0.75, 0.77, 0.82, 1), 20, True))
        zero_dl_lbl = Label(text='YT & Lokal', font_size='10.5sp', bold=True, color=(0.60, 0.62, 0.68, 1), size_hint_x=None, width=dp(85), halign='right')
        zero_dl_lbl.bind(size=zero_dl_lbl.setter('text_size'))
        ai_top.add_widget(zero_dl_lbl)
        self.panel_ai.add_widget(ai_top)

        self.panel_ai.add_widget(self.make_lbl('1. Pilih Provider AI:', 11, (0.62, 0.64, 0.70, 1), 16))
        self.provider_models = {
            'Google Gemini': ('gemini-2.5-flash', 'gemini-3-flash-preview', 'gemini-2.5-pro', 'gemini-2.0-flash', 'Auto-Detect Model Aktif', 'Custom Model ID...'),
            'Groq (Super Cepat)': ('llama-3.3-70b-versatile', 'llama-3.1-8b-instant', 'mixtral-8x7b-32768', 'Custom Model ID...'),
            'OpenAI (ChatGPT)': ('gpt-4o-mini', 'gpt-4o', 'gpt-4.1-mini', 'Custom Model ID...'),
            'DeepSeek': ('deepseek-chat', 'deepseek-reasoner', 'Custom Model ID...'),
            'OpenRouter': ('google/gemini-2.5-flash', 'anthropic/claude-3.5-sonnet', 'deepseek/deepseek-chat', 'Custom Model ID...'),
        }

        saved_provider = self.store.get('auth')['provider'] if (self.store.exists('auth') and 'provider' in self.store.get('auth')) else 'Google Gemini'
        if saved_provider not in self.provider_models:
            saved_provider = 'Google Gemini'

        self.provider_spinner = Spinner(
            text=saved_provider,
            values=tuple(self.provider_models.keys()),
            size_hint_y=None,
            height=dp(42),
            background_normal='',
            background_color=(0.18, 0.16, 0.26, 1),
            color=(0.95, 0.95, 0.98, 1),
            font_size='13sp',
            bold=True
        )
        self.provider_spinner.bind(text=self.on_provider_selected)
        self.panel_ai.add_widget(self.provider_spinner)

        self.panel_ai.add_widget(self.make_lbl('2. Pilih Model AI:', 11, (0.62, 0.64, 0.70, 1), 16))
        initial_models = self.provider_models[saved_provider]
        saved_model = self.store.get('auth')['model'] if (self.store.exists('auth') and 'model' in self.store.get('auth')) else initial_models[0]
        if saved_model not in initial_models:
            saved_model = initial_models[0]

        self.model_spinner = Spinner(
            text=saved_model,
            values=initial_models,
            size_hint_y=None,
            height=dp(42),
            background_normal='',
            background_color=(0.16, 0.16, 0.22, 1),
            color=(0.95, 0.95, 0.98, 1),
            font_size='13sp',
            bold=True
        )
        self.model_spinner.bind(text=self.on_model_selected)
        self.panel_ai.add_widget(self.model_spinner)

        self.custom_model_box = BoxLayout(orientation='vertical', size_hint_y=None, height=0, opacity=0)
        self.custom_model_input = StyledInput(hint_text='Ketik nama model persis (misal: gemini-2.5-flash)')
        self.custom_model_input.bind(text=lambda inst, val: self.update_badge())
        self.custom_model_box.add_widget(self.custom_model_input)
        self.panel_ai.add_widget(self.custom_model_box)

        saved_key = self.store.get('auth')['api_key'] if self.store.exists('auth') else ''
        key_row = BoxLayout(orientation='horizontal', spacing=dp(8), size_hint_y=None, height=dp(46))
        self.api_key_input = StyledInput(text=saved_key, password=True, hint_text='Tempel API Key Provider...')
        self.api_key_input.height = dp(46)
        btn_save_key = RoundedButton(text='SIMPAN KEY', font_size='11.5sp', bold=True, btn_color=(0.18, 0.18, 0.24, 1), radius=10, size_hint_x=None, width=dp(96))
        btn_save_key.bind(on_press=self.save_api_key)
        key_row.add_widget(self.api_key_input)
        key_row.add_widget(btn_save_key)
        self.panel_ai.add_widget(key_row)

        self.btn_analyze_ai = RoundedButton(
            text='ANALISIS MOMEN VIRAL & SUBTITLE (AI)',
            font_size='12sp',
            bold=True,
            btn_color=(0.20, 0.22, 0.28, 1),
            radius=12,
            size_hint_y=None,
            height=dp(48)
        )
        self.btn_analyze_ai.bind(on_press=self.start_ai_analysis)
        self.panel_ai.add_widget(self.btn_analyze_ai)

        info_hint = Label(
            text='Mendukung analisis YouTube maupun audio Video Lokal (Gemini otomatis membuat subtitle & rekomendasi klip).',
            font_size='10.5sp',
            color=(0.60, 0.63, 0.70, 1),
            size_hint_y=None,
            height=dp(36),
            halign='left',
            valign='middle'
        )
        info_hint.bind(size=info_hint.setter('text_size'))
        self.panel_ai.add_widget(info_hint)

        self.ai_results_box = BoxLayout(orientation='vertical', spacing=dp(10), size_hint_y=None)
        self.ai_results_box.bind(minimum_height=self.ai_results_box.setter('height'))
        self.show_empty_ai_placeholder()
        self.panel_ai.add_widget(self.ai_results_box)

        self.mode_container.add_widget(self.panel_manual)
        self.main_box.add_widget(self.mode_container)

        # --- CARD: FORMAT & RESOLUSI ---
        card_fmt = ModernCard()
        card_fmt.add_widget(self.make_lbl('[b]FORMAT & RESOLUSI[/b]', 11.5, (0.75, 0.77, 0.82, 1), 20, True))
        fmt_grid = GridLayout(cols=2, spacing=dp(10), size_hint_y=None, height=dp(96))
        options = [
            ('1080p', 'MP4 • 1080p FHD'),
            ('720p', 'MP4 • 720p HD'),
            ('480p', 'MP4 • 480p Hemat'),
            ('m4a', 'M4A • Audio Jernih'),
        ]
        for key, txt in options:
            btn = RoundedButton(
                text=txt,
                font_size='12.5sp',
                bold=True,
                btn_color=(0.88, 0.16, 0.22, 1) if key == self.selected_format else (0.17, 0.18, 0.23, 1),
                radius=11
            )
            btn.bind(on_press=lambda inst, k=key: self.select_format(k))
            self.format_buttons[key] = btn
            fmt_grid.add_widget(btn)
        card_fmt.add_widget(fmt_grid)
        self.main_box.add_widget(card_fmt)

        # --- CARD: ASPEK RASIO VIDEO (TAB GAYA) ---
        card_ratio = ModernCard()
        card_ratio.add_widget(self.make_lbl('[b]ASPEK RASIO VIDEO[/b]', 11.5, (0.75, 0.77, 0.82, 1), 20, True))
        ratio_grid = GridLayout(cols=2, spacing=dp(10), size_hint_y=None, height=dp(88))
        ratio_options = [
            ('asli', 'Asli (Original)'),
            ('9:16_blur', '9:16 • Shorts Blur'),
            ('9:16_crop', '9:16 • Shorts Full'),
            ('16:9', '16:9 • Lanskap YT'),
        ]
        for r_key, r_txt in ratio_options:
            r_btn = RoundedButton(
                text=r_txt,
                font_size='12sp',
                bold=True,
                btn_color=(0.88, 0.16, 0.22, 1) if r_key == self.selected_ratio else (0.17, 0.18, 0.23, 1),
                radius=11
            )
            r_btn.bind(on_press=lambda inst, k=r_key: self.select_ratio(k))
            self.ratio_buttons[r_key] = r_btn
            ratio_grid.add_widget(r_btn)
        card_ratio.add_widget(ratio_grid)
        self.tab_gaya_box.add_widget(card_ratio)

        # --- CARD: SUBTITLE OTOMATIS (TAB GAYA) ---
        card_sub = ModernCard()
        sub_header = BoxLayout(orientation='horizontal', size_hint_y=None, height=dp(20))
        sub_header.add_widget(self.make_lbl('[b]SUBTITLE OTOMATIS (BURN-IN)[/b]', 11.5, (0.75, 0.77, 0.82, 1), 20, True))
        self.sub_badge_lbl = Label(
            text='OFF',
            font_size='10.5sp',
            bold=True,
            color=(0.55, 0.58, 0.65, 1),
            size_hint_x=None,
            width=dp(60),
            halign='right',
            valign='middle'
        )
        self.sub_badge_lbl.bind(size=self.sub_badge_lbl.setter('text_size'))
        sub_header.add_widget(self.sub_badge_lbl)
        card_sub.add_widget(sub_header)

        self.sub_style_map = {
            'Tanpa Subtitle (Cepat)': 'none',
            'Viral Pop (Kuning Tebal)': 'viral_yellow',
            'Clean Minimal (Putih Elegan)': 'clean_white',
            'Box Gelap (Ala Netflix)': 'box_dark',
            'Neon Cyber (Cyan Ungu)': 'neon_cyber',
        }
        self.sub_style_spinner = Spinner(
            text='Tanpa Subtitle (Cepat)',
            values=tuple(self.sub_style_map.keys()),
            size_hint_y=None,
            height=dp(44),
            background_normal='',
            background_color=(0.16, 0.16, 0.22, 1),
            color=(0.95, 0.95, 0.98, 1),
            font_size='12.5sp',
            bold=True
        )
        self.sub_style_spinner.bind(text=self.on_sub_style_selected)
        card_sub.add_widget(self.sub_style_spinner)

        self.sub_preview_lbl = Label(
            text='Pratinjau: Subtitle nonaktif (proses cepat tanpa render ulang).',
            font_size='11sp',
            color=(0.55, 0.58, 0.65, 1),
            size_hint_y=None,
            height=dp(22),
            halign='center',
            valign='middle'
        )
        self.sub_preview_lbl.bind(size=self.sub_preview_lbl.setter('text_size'))
        card_sub.add_widget(self.sub_preview_lbl)
        self.tab_gaya_box.add_widget(card_sub)

        # --- CARD: WATERMARK CUSTOM (TULISAN / LOGO) (TAB GAYA) ---
        card_wm = ModernCard()
        wm_header = BoxLayout(orientation='horizontal', size_hint_y=None, height=dp(20))
        wm_header.add_widget(self.make_lbl('[b]WATERMARK (TEKS / LOGO)[/b]', 11.5, (0.75, 0.77, 0.82, 1), 20, True))
        self.wm_badge_lbl = Label(
            text='OFF',
            font_size='10.5sp',
            bold=True,
            color=(0.55, 0.58, 0.65, 1),
            size_hint_x=None,
            width=dp(85),
            halign='right',
            valign='middle'
        )
        self.wm_badge_lbl.bind(size=self.wm_badge_lbl.setter('text_size'))
        wm_header.add_widget(self.wm_badge_lbl)
        card_wm.add_widget(wm_header)

        wm_mode_grid = GridLayout(cols=3, spacing=dp(8), size_hint_y=None, height=dp(40))
        for m_key, m_txt in [('none', 'Nonaktif'), ('text', 'Teks Custom'), ('logo', 'Logo Gambar')]:
            m_btn = RoundedButton(
                text=m_txt,
                font_size='11.5sp',
                bold=True,
                btn_color=(0.88, 0.16, 0.22, 1) if m_key == self.selected_wm_mode else (0.17, 0.18, 0.23, 1),
                radius=10
            )
            m_btn.bind(on_press=lambda inst, k=m_key: self.select_wm_mode(k))
            self.wm_mode_buttons[m_key] = m_btn
            wm_mode_grid.add_widget(m_btn)
        card_wm.add_widget(wm_mode_grid)

        self.wm_detail_box = BoxLayout(orientation='vertical', spacing=dp(8), size_hint_y=None, height=0)
        self.wm_detail_box.bind(minimum_height=self.wm_detail_box.setter('height'))

        self.wm_text_input = StyledInput(text=saved_wm_text, hint_text='Ketik watermark (misal: @NamaChannel)')
        self.wm_text_input.bind(text=lambda inst, val: self.save_wm_settings())

        self.wm_logo_row = BoxLayout(orientation='horizontal', spacing=dp(8), size_hint_y=None, height=dp(44))
        logo_init_txt = f'Logo: {os.path.basename(self.wm_logo_path)}' if (self.wm_logo_path and os.path.exists(self.wm_logo_path)) else 'Belum ada file logo dipilih'
        self.wm_logo_lbl = Label(
            text=logo_init_txt,
            font_size='11.5sp',
            color=(0.78, 0.80, 0.86, 1),
            halign='left',
            valign='middle'
        )
        self.wm_logo_lbl.bind(size=self.wm_logo_lbl.setter('text_size'))
        btn_pick_logo = RoundedButton(
            text='PILIH LOGO',
            font_size='11.5sp',
            bold=True,
            btn_color=(0.22, 0.24, 0.32, 1),
            radius=10,
            size_hint_x=None,
            width=dp(102)
        )
        btn_pick_logo.bind(on_press=self.open_logo_picker)
        self.wm_logo_row.add_widget(self.wm_logo_lbl)
        self.wm_logo_row.add_widget(btn_pick_logo)

        self.wm_pos_grid = GridLayout(cols=4, spacing=dp(6), size_hint_y=None, height=dp(36))
        pos_opts = [
            ('top_left', 'Atas Kiri'),
            ('top_right', 'Atas Kanan'),
            ('bottom_left', 'Bawah Kiri'),
            ('center', 'Tengah'),
        ]
        for p_key, p_txt in pos_opts:
            p_btn = RoundedButton(
                text=p_txt,
                font_size='10.5sp',
                bold=True,
                btn_color=(0.88, 0.16, 0.22, 1) if p_key == self.selected_wm_pos else (0.16, 0.16, 0.22, 1),
                radius=9
            )
            p_btn.bind(on_press=lambda inst, k=p_key: self.select_wm_pos(k))
            self.wm_pos_buttons[p_key] = p_btn
            self.wm_pos_grid.add_widget(p_btn)

        card_wm.add_widget(self.wm_detail_box)
        self.refresh_wm_ui()
        self.tab_gaya_box.add_widget(card_wm)

        # --- TOMBOL UTAMA ---
        self.dl_btn = RoundedButton(
            text='MULAI UNDUH SEKARANG',
            font_size='14.5sp',
            bold=True,
            btn_color=(0.90, 0.15, 0.22, 1),
            radius=14,
            size_hint_y=None,
            height=dp(52)
        )
        self.dl_btn.bind(on_press=self.start_main_download)
        self.main_box.add_widget(self.dl_btn)

        # --- TAB PROSES: STATUS & PROGRESS (progress besar + batal) ---
        self.card_status = ModernCard(bg_color=(0.09, 0.09, 0.12, 1))
        self.card_status.add_widget(self.make_lbl('[b]PROSES[/b]', 11.5, (0.75, 0.77, 0.82, 1), 20, True))
        self.progress_bar = ProgressBar(max=100, value=0, size_hint_y=None, height=dp(18))
        self.card_status.add_widget(self.progress_bar)
        prog_row = BoxLayout(orientation='horizontal', size_hint_y=None, height=dp(20))
        self.progress_pct_lbl = Label(
            text='0%',
            font_size='12sp',
            bold=True,
            color=(0.95, 0.95, 0.98, 1),
            size_hint_x=None,
            width=dp(52),
            halign='left',
            valign='middle'
        )
        self.progress_pct_lbl.bind(size=self.progress_pct_lbl.setter('text_size'))
        self.progress_info_lbl = Label(
            text='',
            font_size='11sp',
            color=(0.60, 0.62, 0.68, 1),
            halign='right',
            valign='middle'
        )
        self.progress_info_lbl.bind(size=self.progress_info_lbl.setter('text_size'))
        prog_row.add_widget(self.progress_pct_lbl)
        prog_row.add_widget(self.progress_info_lbl)
        self.card_status.add_widget(prog_row)
        ffmpeg_note = 'FFmpeg Aktif' if FFMPEG_BIN else 'FFmpeg Belum Terdeteksi'
        self.status_label = Label(
            text=f'Siap ({ffmpeg_note}). Hasil di Download/YTClipper.',
            font_size='11.5sp',
            color=(0.75, 0.78, 0.85, 1),
            size_hint_y=None,
            height=dp(58),
            halign='center',
            valign='middle'
        )
        self.status_label.bind(size=self.status_label.setter('text_size'))
        self.card_status.add_widget(self.status_label)
        # FIX v8: tombol BATALKAN — menyetel flag yang diperiksa thread
        # pekerja (download/render); tombol mulai kembali aktif setelah
        # batal (lihat finish_ui).
        self.cancel_btn = RoundedButton(
            text='BATALKAN',
            font_size='13sp',
            bold=True,
            btn_color=(0.17, 0.18, 0.23, 1),
            radius=12,
            size_hint_y=None,
            height=dp(48),
            disabled=True
        )
        self.cancel_btn.bind(on_press=self.request_cancel)
        self.card_status.add_widget(self.cancel_btn)
        self.tab_proses_box.add_widget(self.card_status)

        self.update_badge()
        return root

    # FIX v8: pindah tab (Klip / Gaya / Proses). Hanya tab aktif yang
    # ditampilkan; tombol tab aktif berwarna merah, sisanya netral.
    def switch_tab(self, name):
        if name == getattr(self, 'current_tab', None):
            return
        self.current_tab = name
        self.tab_content.clear_widgets()
        if name == 'klip':
            self.tab_content.add_widget(self.scroll_klip)
        elif name == 'gaya':
            self.tab_content.add_widget(self.scroll_gaya)
        else:
            self.tab_content.add_widget(self.scroll_proses)
        self.nav_klip_btn.set_color((0.90, 0.15, 0.22, 1) if name == 'klip' else (0.17, 0.18, 0.23, 1))
        self.nav_gaya_btn.set_color((0.90, 0.15, 0.22, 1) if name == 'gaya' else (0.17, 0.18, 0.23, 1))
        self.nav_proses_btn.set_color((0.90, 0.15, 0.22, 1) if name == 'proses' else (0.17, 0.18, 0.23, 1))

    # FIX v8: tombol BATALKAN di tab Proses. Menyetel flag yang diperiksa
    # thread pekerja: progress_hook (download yt-dlp) melempar supaya
    # download berhenti, run_ffmpeg_encode mematikan proses FFmpeg, dan
    # loop percobaan berhenti sebelum percobaan berikutnya. File temp
    # dibersihkan oleh blok finally yang sudah ada (prefix temp_tag).
    def request_cancel(self, instance):
        if not self.is_busy:
            return
        if getattr(self, '_cancel_event', None) is not None:
            self._cancel_event.set()
        self.update_status('Membatalkan... (tunggu sebentar)', False, is_live=True)
        if hasattr(self, 'cancel_btn'):
            self.cancel_btn.disabled = True
            self.cancel_btn.text = 'MEMBATALKAN...'

    def on_start(self):
        global FFMPEG_BIN
        if not FFMPEG_BIN:
            FFMPEG_BIN = resolve_ffmpeg_binary()
            if FFMPEG_BIN:
                self.update_status('Siap (FFmpeg Aktif). Hasil di Download/YTClipper.', False, is_success=True)
        if platform == 'android':
            Clock.schedule_once(lambda dt: self.request_android_permissions(), 0.5)

    def request_android_permissions(self):
        if platform == 'android':
            try:
                from android.permissions import Permission, request_permissions
                perms = [
                    Permission.WRITE_EXTERNAL_STORAGE,
                    Permission.READ_EXTERNAL_STORAGE
                ]
                if hasattr(Permission, 'READ_MEDIA_IMAGES'):
                    perms.append(Permission.READ_MEDIA_IMAGES)
                if hasattr(Permission, 'READ_MEDIA_VIDEO'):
                    perms.append(Permission.READ_MEDIA_VIDEO)
                request_permissions(perms)
            except Exception:
                pass

    def make_lbl(self, text, size, color, height, markup=False):
        lbl = Label(text=text, markup=markup, font_size=f'{size}sp', color=color, size_hint_y=None, height=dp(height), halign='left')
        lbl.bind(size=lbl.setter('text_size'))
        return lbl

    def switch_source_type(self, src_type):
        if self.source_type == src_type:
            return
        self.source_type = src_type
        self.src_input_container.clear_widgets()
        if src_type == 'youtube':
            self.btn_src_yt.set_color((0.88, 0.16, 0.22, 1))
            self.btn_src_local.set_color((0.17, 0.18, 0.23, 1))
            self.src_badge_lbl.text = 'LINK YOUTUBE'
            self.src_badge_lbl.color = (1.0, 0.42, 0.45, 1)
            self.src_input_container.add_widget(self.box_src_yt)
            self.dl_btn.text = 'MULAI UNDUH SEKARANG'
        else:
            self.btn_src_local.set_color((0.88, 0.16, 0.22, 1))
            self.btn_src_yt.set_color((0.17, 0.18, 0.23, 1))
            self.src_badge_lbl.text = 'VIDEO LOKAL'
            self.src_badge_lbl.color = (1.0, 0.42, 0.45, 1)
            self.src_input_container.add_widget(self.box_src_local)
            self.dl_btn.text = 'PROSES & POTONG VIDEO LOKAL'

    def switch_mode(self, mode):
        if self.current_mode == mode:
            return
        self.current_mode = mode
        self.mode_container.clear_widgets()
        if mode == 'manual':
            self.tab_manual_btn.set_color((0.90, 0.15, 0.22, 1))
            self.tab_ai_btn.set_color((0.14, 0.14, 0.19, 1))
            self.mode_container.add_widget(self.panel_manual)
        else:
            self.tab_ai_btn.set_color((0.90, 0.15, 0.22, 1))
            self.tab_manual_btn.set_color((0.14, 0.14, 0.19, 1))
            self.mode_container.add_widget(self.panel_ai)

    def on_provider_selected(self, spinner, provider_name):
        models = self.provider_models.get(provider_name, ('gemini-2.5-flash', 'Custom Model ID...'))
        self.model_spinner.values = models
        self.model_spinner.text = models[0]
        self.on_model_selected(self.model_spinner, models[0])

    def on_model_selected(self, spinner, text):
        if text == 'Custom Model ID...':
            self.custom_model_box.height = dp(50)
            self.custom_model_box.opacity = 1
        else:
            self.custom_model_box.height = 0
            self.custom_model_box.opacity = 0
        self.update_badge()

    def get_active_model(self):
        if self.model_spinner.text == 'Custom Model ID...':
            val = self.custom_model_input.text.strip()
            return val if val else 'gemini-2.5-flash'
        return self.model_spinner.text

    def update_badge(self):
        self.model_badge.text = self.get_active_model().split('/')[-1].upper()[:18]

    def save_api_key(self, instance):
        key = self.api_key_input.text.strip()
        if not key:
            self.update_status('Masukkan API Key terlebih dahulu!', True)
            return
        self.store.put(
            'auth',
            api_key=key,
            provider=self.provider_spinner.text,
            model=self.get_active_model()
        )
        self.update_status(f'API Key & model {self.provider_spinner.text} tersimpan.', False, is_success=True)

    def show_empty_ai_placeholder(self):
        self.ai_results_box.clear_widgets()
        box = ModernCard(bg_color=(0.08, 0.08, 0.11, 1))
        lbl = Label(
            text='Tempel link YouTube atau pilih Video Lokal di atas, isi API Key, lalu tekan Analisis untuk mencari momen klip & subtitle otomatis.',
            font_size='11sp',
            color=(0.55, 0.58, 0.65, 1),
            size_hint_y=None,
            height=dp(48),
            halign='center',
            valign='middle'
        )
        lbl.bind(size=lbl.setter('text_size'))
        box.add_widget(lbl)
        self.ai_results_box.add_widget(box)

    def paste_url(self, instance):
        try:
            clip = Clipboard.paste()
            if clip:
                self.url_input.text = clip.strip()
                self.update_status('Tautan berhasil ditempel.', False)
        except Exception:
            self.update_status('Gagal membaca clipboard.', True)

    def clear_inputs(self, instance):
        if self.is_busy:
            return
        self.url_input.text = ''
        self.local_video_path = ''
        self.local_srt_path = ''
        self.cached_local_sub_cues = []
        self.cached_local_video_for_cues = ''
        self.local_file_lbl.text = 'Belum ada file video lokal dipilih (MP4/MKV/MOV).'
        self.start_input.text = ''
        self.end_input.text = ''
        self.ai_prefill_lbl.text = ''
        self.progress_bar.value = 0
        self.update_status('Kolom dibersihkan. Siap digunakan.', False)

    def open_local_video_picker(self, instance):
        if self.is_busy:
            return
        if platform == 'android':
            try:
                from android import activity
                from jnius import autoclass

                Intent = autoclass('android.content.Intent')
                PythonActivity = autoclass('org.kivy.android.PythonActivity')

                def _on_video_result(request_code, result_code, intent):
                    if request_code != 9043:
                        return
                    activity.unbind(on_activity_result=_on_video_result)
                    if result_code == -1 and intent is not None:
                        uri = intent.getData()
                        if uri is not None:
                            threading.Thread(target=self._resolve_android_video_uri, args=(uri,), daemon=True).start()

                activity.bind(on_activity_result=_on_video_result)
                pick_intent = Intent(Intent.ACTION_GET_CONTENT)
                pick_intent.setType('video/*')
                pick_intent.addCategory(Intent.CATEGORY_OPENABLE)
                PythonActivity.mActivity.startActivityForResult(pick_intent, 9043)
                return
            except Exception as e:
                self.update_status(f'Gagal membuka pemilih video: {str(e)[:60]}', True)
                return

        for folder in ('~/Downloads/YTClipper', '~/Downloads', '~/Videos'):
            exp = os.path.expanduser(folder)
            if os.path.isdir(exp):
                vids = [
                    os.path.join(exp, fn) for fn in os.listdir(exp)
                    if fn.lower().endswith(('.mp4', '.mkv', '.mov', '.webm')) and not fn.startswith('_tmp_')
                ]
                if vids:
                    vids.sort(key=os.path.getmtime, reverse=True)
                    chosen = vids[0]
                    self._set_selected_local_video(chosen, os.path.basename(chosen))
                    return
        self.update_status('Simpan file video (.mp4) di folder Downloads atau Videos.', True)

    def _resolve_android_video_uri(self, uri):
        Clock.schedule_once(lambda dt: self.set_progress(15, 'Memuat video lokal dari penyimpanan...'))
        try:
            from jnius import autoclass
            PythonActivity = autoclass('org.kivy.android.PythonActivity')
            OpenableColumns = autoclass('android.provider.OpenableColumns')
            resolver = PythonActivity.mActivity.getContentResolver()

            display_name = f'local_video_{int(time.time())}.mp4'
            try:
                cursor = resolver.query(uri, None, None, None, None)
                if cursor is not None:
                    if cursor.moveToFirst():
                        name_idx = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                        if name_idx != -1:
                            raw_dn = cursor.getString(name_idx)
                            if raw_dn:
                                display_name = raw_dn
                    cursor.close()
            except Exception:
                pass

            direct_candidates = [
                os.path.join('/storage/emulated/0/Download/YTClipper', display_name),
                os.path.join('/storage/emulated/0/Download', display_name),
                os.path.join('/storage/emulated/0/Movies', display_name),
                os.path.join('/storage/emulated/0/DCIM/Camera', display_name),
            ]
            for dc in direct_candidates:
                if os.path.isfile(dc) and os.path.getsize(dc) > 1024:
                    Clock.schedule_once(lambda dt, p=dc, n=display_name: self._set_selected_local_video(p, n))
                    return

            data_dir = self.user_data_dir if hasattr(self, 'user_data_dir') else '.'
            os.makedirs(data_dir, exist_ok=True)
            for old_f in os.listdir(data_dir):
                if old_f.startswith('picked_local_'):
                    try:
                        os.remove(os.path.join(data_dir, old_f))
                    except Exception:
                        pass

            ext = os.path.splitext(display_name)[1] or '.mp4'
            dest_path = os.path.join(data_dir, f'picked_local_{int(time.time())}{ext}')
            inp_stream = resolver.openInputStream(uri)
            if inp_stream is None:
                raise RuntimeError('Tidak dapat membaca stream video dari galeri.')

            buf = bytearray(262144)
            with open(dest_path, 'wb') as out_f:
                while True:
                    n = inp_stream.read(buf)
                    if n <= 0:
                        break
                    out_f.write(buf[:n])
            inp_stream.close()

            Clock.schedule_once(lambda dt, p=dest_path, n=display_name: self._set_selected_local_video(p, n))
        except Exception as e:
            Clock.schedule_once(lambda dt: self.finish_ui(f'Gagal memuat video lokal: {str(e)[:75]}', True, 0))

    def _set_selected_local_video(self, path, display_name):
        self.local_video_path = path
        self.cached_local_sub_cues = []
        self.cached_local_video_for_cues = ''
        size_mb = round(os.path.getsize(path) / (1024 * 1024), 1)
        self.local_file_lbl.text = f'Terpilih: {display_name[:36]} ({size_mb} MB)'

        srt_cand = os.path.splitext(path)[0] + '.srt'
        if os.path.isfile(srt_cand):
            self.local_srt_path = srt_cand
            self.update_status(f'Video & file subtitle .srt lokal dimuat ({size_mb} MB).', False, is_success=True)
        else:
            self.local_srt_path = ''
            self.update_status(f'Video lokal siap diedit/dianalisis AI ({size_mb} MB).', False, is_success=True)
        self.progress_bar.value = 0

    def select_format(self, key):
        self.selected_format = key
        for k, btn in self.format_buttons.items():
            btn.set_color((0.88, 0.16, 0.22, 1) if k == key else (0.17, 0.18, 0.23, 1))

    def select_ratio(self, key):
        self.selected_ratio = key
        for k, btn in self.ratio_buttons.items():
            btn.set_color((0.88, 0.16, 0.22, 1) if k == key else (0.17, 0.18, 0.23, 1))

    def select_wm_mode(self, mode):
        self.selected_wm_mode = mode
        for k, btn in self.wm_mode_buttons.items():
            btn.set_color((0.88, 0.16, 0.22, 1) if k == mode else (0.17, 0.18, 0.23, 1))
        self.refresh_wm_ui()
        self.save_wm_settings()

    def select_wm_pos(self, pos_key):
        self.selected_wm_pos = pos_key
        for k, btn in self.wm_pos_buttons.items():
            btn.set_color((0.88, 0.16, 0.22, 1) if k == pos_key else (0.16, 0.16, 0.22, 1))
        self.save_wm_settings()

    def refresh_wm_ui(self):
        self.wm_detail_box.clear_widgets()
        if self.selected_wm_mode == 'none':
            self.wm_badge_lbl.text = 'OFF'
            self.wm_badge_lbl.color = (0.55, 0.58, 0.65, 1)
            self.wm_detail_box.height = 0
            self.wm_detail_box.opacity = 0
        elif self.selected_wm_mode == 'text':
            self.wm_badge_lbl.text = 'TEKS AKTIF'
            self.wm_badge_lbl.color = (1.0, 0.42, 0.45, 1)
            self.wm_detail_box.opacity = 1
            self.wm_detail_box.add_widget(self.wm_text_input)
            self.wm_detail_box.add_widget(self.wm_pos_grid)
        elif self.selected_wm_mode == 'logo':
            self.wm_badge_lbl.text = 'LOGO AKTIF'
            self.wm_badge_lbl.color = (1.0, 0.42, 0.45, 1)
            self.wm_detail_box.opacity = 1
            self.wm_detail_box.add_widget(self.wm_logo_row)
            self.wm_detail_box.add_widget(self.wm_pos_grid)

    def save_wm_settings(self):
        try:
            self.store.put(
                'watermark',
                mode=self.selected_wm_mode,
                pos=self.selected_wm_pos,
                text=self.wm_text_input.text.strip(),
                logo_path=self.wm_logo_path
            )
        except Exception:
            pass

    def open_logo_picker(self, instance):
        if platform == 'android':
            try:
                from android import activity
                from jnius import autoclass

                Intent = autoclass('android.content.Intent')
                PythonActivity = autoclass('org.kivy.android.PythonActivity')

                def _on_activity_result(request_code, result_code, intent):
                    if request_code != 9042:
                        return
                    activity.unbind(on_activity_result=_on_activity_result)
                    if result_code == -1 and intent is not None:
                        uri = intent.getData()
                        if uri is not None:
                            self._copy_android_uri_to_logo(uri)

                activity.bind(on_activity_result=_on_activity_result)
                pick_intent = Intent(Intent.ACTION_GET_CONTENT)
                pick_intent.setType('image/*')
                pick_intent.addCategory(Intent.CATEGORY_OPENABLE)
                PythonActivity.mActivity.startActivityForResult(pick_intent, 9042)
                return
            except Exception as e:
                self.update_status(f'Gagal membuka galeri: {str(e)[:60]}', True)
                return

        for folder in ('~/Pictures', '~/Downloads'):
            exp = os.path.expanduser(folder)
            if os.path.isdir(exp):
                for fn in os.listdir(exp):
                    if fn.lower().endswith(('.png', '.jpg', '.jpeg')):
                        self.wm_logo_path = os.path.join(exp, fn)
                        self.wm_logo_lbl.text = f'Logo: {fn}'
                        self.save_wm_settings()
                        self.update_status(f'Logo dipilih: {fn}', False, is_success=True)
                        return
        self.update_status('Simpan file logo (.png/.jpg) di folder Pictures atau Download.', True)

    def _copy_android_uri_to_logo(self, uri):
        try:
            from jnius import autoclass
            PythonActivity = autoclass('org.kivy.android.PythonActivity')
            resolver = PythonActivity.mActivity.getContentResolver()
            inp_stream = resolver.openInputStream(uri)
            if inp_stream is None:
                raise RuntimeError('Stream gambar kosong.')

            data_dir = self.user_data_dir if hasattr(self, 'user_data_dir') else '.'
            dest_path = os.path.join(data_dir, 'custom_watermark_logo.png')
            buf = bytearray(65536)
            with open(dest_path, 'wb') as f:
                while True:
                    n = inp_stream.read(buf)
                    if n <= 0:
                        break
                    f.write(buf[:n])
            inp_stream.close()

            def _ui_done(dt):
                self.wm_logo_path = dest_path
                self.wm_logo_lbl.text = 'Logo: custom_watermark_logo.png'
                self.save_wm_settings()
                self.update_status('Logo berhasil dimuat dari Galeri!', False, is_success=True)

            Clock.schedule_once(_ui_done)
        except Exception as e:
            Clock.schedule_once(lambda dt: self.update_status(f'Gagal membaca logo: {str(e)[:70]}', True))

    def on_sub_style_selected(self, spinner, text):
        style_key = self.sub_style_map.get(text, 'none')
        self.selected_sub_style = style_key
        if style_key == 'none':
            self.sub_badge_lbl.text = 'OFF'
            self.sub_badge_lbl.color = (0.55, 0.58, 0.65, 1)
            self.sub_preview_lbl.text = 'Pratinjau: Subtitle nonaktif (proses cepat tanpa render ulang).'
            self.sub_preview_lbl.color = (0.55, 0.58, 0.65, 1)
        elif style_key == 'viral_yellow':
            self.sub_badge_lbl.text = 'AKTIF'
            self.sub_badge_lbl.color = (1.0, 0.42, 0.45, 1)
            self.sub_preview_lbl.text = 'CONTOH GAYA VIRAL POP KUNING TEBAL'
            self.sub_preview_lbl.color = (1.0, 0.88, 0.15, 1)
        elif style_key == 'clean_white':
            self.sub_badge_lbl.text = 'AKTIF'
            self.sub_badge_lbl.color = (1.0, 0.42, 0.45, 1)
            self.sub_preview_lbl.text = 'Contoh Gaya Clean Minimal Putih Elegan'
            self.sub_preview_lbl.color = (0.95, 0.96, 0.99, 1)
        elif style_key == 'box_dark':
            self.sub_badge_lbl.text = 'AKTIF'
            self.sub_badge_lbl.color = (1.0, 0.42, 0.45, 1)
            self.sub_preview_lbl.text = '[ Contoh Gaya Box Gelap Ala Netflix ]'
            self.sub_preview_lbl.color = (0.85, 0.90, 0.98, 1)
        elif style_key == 'neon_cyber':
            self.sub_badge_lbl.text = 'AKTIF'
            self.sub_badge_lbl.color = (1.0, 0.42, 0.45, 1)
            self.sub_preview_lbl.text = 'CONTOH GAYA NEON CYBER CYAN UNGU'
            self.sub_preview_lbl.color = (0.36, 0.92, 0.95, 1)

    def sec_to_mmss(self, seconds):
        sec = max(0, int(float(seconds)))
        m, s = divmod(sec, 60)
        h, m = divmod(m, 60)
        if h > 0:
            return f'{h:02d}:{m:02d}:{s:02d}'
        return f'{m:02d}:{s:02d}'

    def time_to_sec(self, t_str):
        parts = [int(float(p)) for p in t_str.strip().split(':')]
        if len(parts) == 2:
            return parts[0] * 60 + parts[1]
        if len(parts) == 3:
            return parts[0] * 3600 + parts[1] * 60 + parts[2]
        return int(parts[0])

    def make_unique_path(self, directory, filename):
        base, ext = os.path.splitext(filename)
        candidate = os.path.join(directory, filename)
        counter = 2
        while os.path.exists(candidate):
            candidate = os.path.join(directory, f'{base} ({counter}){ext}')
            counter += 1
        return candidate

    def is_valid_youtube_url(self, url):
        return bool(re.match(r'^https?://(www\.|m\.|music\.)?(youtube\.com|youtu\.be)/.+', url.strip(), re.IGNORECASE))

    def probe_local_video_info(self, video_path):
        w, h, dur = 0, 0, 0
        if not FFMPEG_BIN or not os.path.isfile(video_path):
            return w, h, dur
        try:
            proc = subprocess.run([FFMPEG_BIN, '-i', video_path], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            out = (proc.stdout + proc.stderr).decode('utf-8', errors='ignore')
            m_dur = re.search(r'Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)', out)
            if m_dur:
                dur = int(m_dur.group(1)) * 3600 + int(m_dur.group(2)) * 60 + float(m_dur.group(3))
            m_res = re.search(r'Video:.*?(\d{2,5})x(\d{2,5})', out)
            if m_res:
                w, h = int(m_res.group(1)), int(m_res.group(2))
        except Exception:
            pass
        return w, h, dur

    def parse_srt_file(self, srt_path, offset_sec=0, end_sec=None):
        if not srt_path or not os.path.isfile(srt_path):
            return []
        try:
            with open(srt_path, 'r', encoding='utf-8', errors='ignore') as f:
                content = f.read()
        except Exception:
            return []

        blocks = re.split(r'\n\s*\n', content.strip())
        cues = []
        for blk in blocks:
            lines = [l.strip() for l in blk.splitlines() if l.strip()]
            if len(lines) < 2:
                continue
            time_line = lines[1] if '-->' in lines[1] else (lines[0] if '-->' in lines[0] else '')
            if '-->' not in time_line:
                continue
            m = re.findall(r'(\d+):(\d+):(\d+)[,\.](\d+)', time_line)
            if len(m) < 2:
                continue
            st = int(m[0][0]) * 3600 + int(m[0][1]) * 60 + int(m[0][2]) + int(m[0][3]) / 1000.0
            en = int(m[1][0]) * 3600 + int(m[1][1]) * 60 + int(m[1][2]) + int(m[1][3]) / 1000.0
            txt_idx = 2 if '-->' in lines[1] else 1
            txt = ' '.join(lines[txt_idx:]).strip()
            if not txt:
                continue
            if end_sec is not None:
                if en <= offset_sec or st >= end_sec:
                    continue
                st = max(0.0, st - offset_sec)
                en = min(float(end_sec - offset_sec), en - offset_sec)
            if en - st >= 0.2:
                cues.append((round(st, 2), round(en, 2), txt))
        return cues

    def start_ai_analysis(self, instance):
        if self.is_busy:
            return
        api_key = self.api_key_input.text.strip()
        provider = self.provider_spinner.text
        model_id = self.get_active_model()

        if not api_key:
            self.update_status(f'Masukkan API Key {provider} lalu klik Simpan Key!', True)
            return

        if self.source_type == 'local':
            if not self.local_video_path or not os.path.isfile(self.local_video_path):
                self.update_status('Pilih file video lokal terlebih dahulu!', True)
                return
            self.is_busy = True
            self.btn_analyze_ai.disabled = True
            self.btn_analyze_ai.set_color((0.35, 0.28, 0.48, 1))
            self.btn_analyze_ai.text = f'MENGANALISIS AUDIO VIDEO ({model_id})...'
            self.progress_bar.value = 18
            self.update_status('Mengekstrak audio ringan dari video lokal untuk AI...', False, is_live=True)
            threading.Thread(
                target=self.run_local_ai_pipeline,
                args=(self.local_video_path, api_key, provider, model_id),
                daemon=True
            ).start()
            return

        url = self.url_input.text.strip()
        if not url:
            self.update_status('Masukkan tautan video YouTube dahulu!', True)
            return
        if not self.is_valid_youtube_url(url):
            self.update_status('Tautan tidak valid! Gunakan link youtube.com atau youtu.be.', True)
            return

        self.is_busy = True
        self.btn_analyze_ai.disabled = True
        self.btn_analyze_ai.set_color((0.35, 0.28, 0.48, 1))
        self.btn_analyze_ai.text = f'MEMINDAI TRANSKRIP ({model_id})...'
        self.progress_bar.value = 20
        self.update_status('Mengambil metadata & transkrip (anti-limit)...', False, is_live=True)

        threading.Thread(
            target=self.run_ai_pipeline,
            args=(url, api_key, provider, model_id),
            daemon=True
        ).start()

    def _extract_yt_info_safe(self, url):
        client_sets = [
            ['tv_embedded', 'ios'],
            ['visionos', 'android'],
            ['mweb']
        ]
        last_err = None
        for clients in client_sets:
            ydl_opts = {
                'skip_download': True,
                'ignore_no_formats_error': True,
                'check_formats': False,
                'quiet': True,
                'no_warnings': True,
                'socket_timeout': 25,
                'retries': 2,
                'extractor_args': {'youtube': {'player_client': clients}},
                'logger': LiveLogger(lambda m: None),
            }
            try:
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(url, download=False)
                    if info:
                        return info
            except Exception as e:
                last_err = e
                time.sleep(1.0)
        if last_err:
            raise last_err
        raise RuntimeError('Gagal membaca info video YouTube.')

    def _fetch_single_subtitle_track(self, track_url):
        ydl_net = yt_dlp.YoutubeDL({'quiet': True, 'no_warnings': True, 'socket_timeout': 20})
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36',
            'Accept-Language': 'id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7',
        }
        for attempt in range(2):
            try:
                req = YdlRequest(track_url, headers=headers)
                return ydl_net.urlopen(req).read().decode('utf-8', errors='ignore')
            except Exception as e:
                if '429' in str(e) and attempt == 0:
                    time.sleep(2.5)
                    continue
                raise

    def _pick_best_track(self, info):
        subs = info.get('subtitles') or {}
        auto_subs = info.get('automatic_captions') or {}
        chosen_tracks = None
        for lang in ['id', 'en']:
            if lang in subs and subs[lang]:
                chosen_tracks = subs[lang]
                break
            if lang in auto_subs and auto_subs[lang]:
                chosen_tracks = auto_subs[lang]
                break
        if not chosen_tracks:
            for tracks in list(subs.values()) + list(auto_subs.values()):
                if tracks:
                    chosen_tracks = tracks
                    break
        if not chosen_tracks:
            return None
        for tr in chosen_tracks:
            if tr.get('ext') == 'json3':
                return tr.get('url')
        return chosen_tracks[0].get('url')

    def fetch_transcript_text(self, url):
        info = self._extract_yt_info_safe(url)
        title = info.get('title', 'Video YouTube')
        duration = info.get('duration', 0)
        description = (info.get('description') or '')[:2500]
        chapters = info.get('chapters') or []

        track_url = self._pick_best_track(info)
        if track_url:
            try:
                raw_data = self._fetch_single_subtitle_track(track_url)
                lines = []
                try:
                    parsed = json.loads(raw_data)
                    for ev in parsed.get('events', []):
                        t_ms = ev.get('tStartMs', 0)
                        segs = ev.get('segs', [])
                        txt = ''.join(s.get('utf8', '') for s in segs).replace('\n', ' ').strip()
                        if txt:
                            lines.append(f'[{self.sec_to_mmss(t_ms / 1000.0)}] {txt}')
                except Exception:
                    clean_txt = re.sub(r'<[^>]+>', ' ', raw_data)
                    lines.append(clean_txt[:15000])

                transcript_joined = '\n'.join(lines).strip()
                if transcript_joined:
                    if len(transcript_joined) > 18000:
                        transcript_joined = transcript_joined[:18000]
                    return title, duration, transcript_joined, True
            except Exception:
                pass

        fallback_lines = [f'Judul Video: {title}', f'Durasi Total: {self.sec_to_mmss(duration)}']
        if chapters:
            fallback_lines.append('Daftar Bab (Chapters):')
            for ch in chapters:
                st = self.sec_to_mmss(ch.get('start_time', 0))
                en = self.sec_to_mmss(ch.get('end_time', 0))
                ch_title = ch.get('title', '')
                fallback_lines.append(f'- [{st} - {en}] {ch_title}')
        if description:
            fallback_lines.append(f'Deskripsi Video:\n{description}')
        if len(fallback_lines) <= 2 and duration <= 0:
            raise RuntimeError('Video ini tidak memiliki transkrip maupun informasi bab.')
        return title, duration, '\n'.join(fallback_lines), False

    def ydl_http_json(self, ydl_net, url, payload=None, headers=None, raw_bytes=None):
        req_headers = headers or {}
        if raw_bytes is not None:
            data_bytes = raw_bytes
        elif payload is not None:
            data_bytes = json.dumps(payload).encode('utf-8')
        else:
            data_bytes = None
        req = YdlRequest(url, data=data_bytes, headers=req_headers)
        try:
            raw = ydl_net.urlopen(req).read().decode('utf-8', errors='ignore')
            return 200, json.loads(raw)
        except Exception as e:
            err_body = ''
            status_code = 0
            if hasattr(e, 'status'):
                status_code = getattr(e, 'status', 0)
            if hasattr(e, 'response') and e.response is not None:
                status_code = getattr(e.response, 'status', status_code)
                try:
                    err_body = e.response.read().decode('utf-8', errors='ignore')
                except Exception:
                    err_body = ''
            if err_body:
                try:
                    err_json = json.loads(err_body)
                    msg = err_json.get('error', {}).get('message', err_body[:120])
                    return status_code, {'_http_error': msg}
                except Exception:
                    return status_code, {'_http_error': err_body[:120]}
            return status_code, {'_http_error': str(e)}

    def upload_audio_to_gemini_files(self, ydl_net, api_key, audio_path):
        file_size = os.path.getsize(audio_path)
        start_url = f'https://generativelanguage.googleapis.com/upload/v1beta/files?key={api_key}'
        start_headers = {
            'X-Goog-Upload-Protocol': 'resumable',
            'X-Goog-Upload-Command': 'start',
            'X-Goog-Upload-Header-Content-Length': str(file_size),
            'X-Goog-Upload-Header-Content-Type': 'audio/mp3',
            'Content-Type': 'application/json',
        }
        start_body = json.dumps({'file': {'display_name': os.path.basename(audio_path)}}).encode('utf-8')
        req = YdlRequest(start_url, data=start_body, headers=start_headers)
        resp = ydl_net.urlopen(req)
        upload_url = resp.headers.get('X-Goog-Upload-URL') or resp.headers.get('x-goog-upload-url')
        if not upload_url:
            raise RuntimeError('Gagal mendapatkan URL upload Gemini Files API.')

        with open(audio_path, 'rb') as f:
            audio_bytes = f.read()

        up_headers = {
            'Content-Length': str(file_size),
            'X-Goog-Upload-Offset': '0',
            'X-Goog-Upload-Command': 'upload, finalize',
        }
        code, res_json = self.ydl_http_json(ydl_net, upload_url, headers=up_headers, raw_bytes=audio_bytes)
        if code != 200 or 'file' not in res_json:
            raise RuntimeError(res_json.get('_http_error', f'Upload audio gagal (HTTP {code})'))
        return res_json['file']['uri']

    def run_local_ai_pipeline(self, video_path, api_key, provider, model_id):
        data_dir = self.user_data_dir if hasattr(self, 'user_data_dir') else '.'
        temp_audio = os.path.join(data_dir, f'_tmp_ai_audio_{int(time.time())}.mp3')
        try:
            _, _, dur = self.probe_local_video_info(video_path)
            vid_name = os.path.basename(video_path)
            dur_str = self.sec_to_mmss(dur)
            srt_cues = self.parse_srt_file(self.local_srt_path)

            if provider == 'Google Gemini':
                if not FFMPEG_BIN:
                    raise RuntimeError('FFmpeg dibutuhkan untuk mengekstrak audio video lokal.')

                cmd = [
                    FFMPEG_BIN, '-y', '-threads', '2',
                    '-i', video_path,
                    '-vn', '-ac', '1', '-ar', '16000', '-b:a', '24k',
                    temp_audio
                ]
                proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                if proc.returncode != 0 or not os.path.isfile(temp_audio):
                    raise RuntimeError('Gagal mengekstrak trek audio dari video lokal.')

                Clock.schedule_once(lambda dt: self.set_progress(45, 'Mengunggah audio ringan ke Gemini AI...'))
                ydl_net = yt_dlp.YoutubeDL({'quiet': True, 'no_warnings': True, 'socket_timeout': 60})
                file_uri = self.upload_audio_to_gemini_files(ydl_net, api_key, temp_audio)

                Clock.schedule_once(lambda dt: self.set_progress(72, 'Gemini mendengarkan video & membuat klip + subtitle...'))
                prompt = (
                    f'Dengarkan audio dari video "{vid_name}" (durasi total {dur_str}) ini.\n'
                    f'Tugasmu ada 2:\n'
                    f'1. Temukan 4 potongan segmen terbaik (durasi masing-masing 25-75 detik, timestamp tidak melebihi {dur_str}) '
                    f'berkategori "VIRAL" (hook emosional/menarik) dan "DAGING" (ilmu padat/praktis).\n'
                    f'2. Buat transkrip subtitle lengkap dengan timestamp akurat untuk seluruh percakapan penting di video ini.\n'
                    f'Balas HANYA JSON object valid tanpa markdown dengan format persis:\n'
                    f'{{"clips": [{{"type": "VIRAL", "title": "Judul Singkat", "start": "MM:SS", "end": "MM:SS", "reason": "Alasan 1 kalimat"}}], '
                    f'"subtitles": [{{"start": "MM:SS", "end": "MM:SS", "text": "Teks ucapan singkat"}}]}}'
                )

                candidates = [model_id] if model_id != 'Auto-Detect Model Aktif' else []
                for fb in ['gemini-2.5-flash', 'gemini-3-flash-preview', 'gemini-2.0-flash']:
                    if fb not in candidates:
                        candidates.append(fb)

                payload = {
                    'contents': [{
                        'parts': [
                            {'file_data': {'mime_type': 'audio/mp3', 'file_uri': file_uri}},
                            {'text': prompt}
                        ]
                    }],
                    'generationConfig': {'temperature': 0.35}
                }

                raw_text = None
                used_model = candidates[0]
                last_err = 'Gagal memanggil Gemini.'
                for m_name in candidates:
                    endpoint = f'https://generativelanguage.googleapis.com/v1beta/models/{m_name}:generateContent?key={api_key}'
                    code, res_json = self.ydl_http_json(ydl_net, endpoint, payload=payload, headers={'Content-Type': 'application/json'})
                    if code == 200 and 'candidates' in res_json:
                        raw_text = res_json['candidates'][0]['content']['parts'][0]['text'].strip()
                        used_model = m_name
                        break
                    last_err = res_json.get('_http_error', f'HTTP {code}')
                if not raw_text:
                    raise RuntimeError(last_err)

                raw_text = re.sub(r'^```(?:json)?\s*|\s*```$', '', raw_text, flags=re.MULTILINE).strip()
                m_obj = re.search(r'\{.*\}', raw_text, flags=re.DOTALL)
                if m_obj:
                    raw_text = m_obj.group(0)
                parsed_obj = json.loads(raw_text)
                clips = parsed_obj.get('clips') or []
                ai_subs = parsed_obj.get('subtitles') or []

                generated_cues = []
                for item in ai_subs:
                    try:
                        st = float(self.time_to_sec(str(item.get('start', '00:00'))))
                        en = float(self.time_to_sec(str(item.get('end', '00:02'))))
                        tx = str(item.get('text', '')).strip()
                        if tx and en > st:
                            generated_cues.append((st, en, tx))
                    except Exception:
                        pass

                if generated_cues:
                    self.cached_local_sub_cues = generated_cues
                    self.cached_local_video_for_cues = video_path

                if not clips:
                    raise RuntimeError('AI tidak menemukan segmen klip pada video lokal.')

                sub_count = len(generated_cues)
                Clock.schedule_once(
                    lambda dt: self.finish_ai_ui(
                        clips,
                        f'{provider} • {used_model} ({sub_count} baris subtitle AI siap)',
                        True
                    )
                )
            else:
                if not srt_cues:
                    raise RuntimeError('Untuk video lokal tanpa file .srt, gunakan provider Google Gemini agar AI bisa mendengar audio video!')
                transcript_lines = [f'[{self.sec_to_mmss(st)}] {tx}' for st, _, tx in srt_cues[:350]]
                joined_tr = '\n'.join(transcript_lines)
                prompt = (
                    f'Berikut transkrip subtitle dari video "{vid_name}" (durasi {dur_str}):\n\n'
                    f'{joined_tr}\n\n'
                    f'Temukan 4 potongan segmen terbaik (25-75 detik) berkategori "VIRAL" dan "DAGING". '
                    f'Balas HANYA JSON array: [{{"type": "VIRAL", "title": "Judul", "start": "MM:SS", "end": "MM:SS", "reason": "Alasan"}}]'
                )
                raw_text, used_model = self.call_ai_provider(provider, model_id, api_key, prompt)
                raw_text = re.sub(r'^```(?:json)?\s*|\s*```$', '', raw_text, flags=re.MULTILINE).strip()
                m_arr = re.search(r'\[.*\]', raw_text, flags=re.DOTALL)
                if m_arr:
                    raw_text = m_arr.group(0)
                clips = json.loads(raw_text)
                Clock.schedule_once(lambda dt: self.finish_ai_ui(clips, f'{provider} • {used_model}', True))

        except Exception as e:
            err_clean = re.sub(r'\x1b\[[0-9;]*m', '', str(e))[:105]
            Clock.schedule_once(lambda dt: self.fail_ai_ui(f'Gagal AI Lokal: {err_clean}'))
        finally:
            if os.path.exists(temp_audio):
                try:
                    os.remove(temp_audio)
                except Exception:
                    pass

    def discover_gemini_models(self, ydl_net, api_key):
        list_url = f'https://generativelanguage.googleapis.com/v1beta/models?key={api_key}'
        code, data = self.ydl_http_json(ydl_net, list_url)
        if code != 200 or 'models' not in data:
            return []
        found = []
        for m in data.get('models', []):
            methods = m.get('supportedGenerationMethods', [])
            name = m.get('name', '').replace('models/', '')
            if 'generateContent' in methods and name:
                found.append(name)
        flash_first = [n for n in found if 'flash' in n.lower()]
        others = [n for n in found if 'flash' not in n.lower()]
        return flash_first + others

    def call_ai_provider(self, provider, model_id, api_key, prompt):
        ydl_net = yt_dlp.YoutubeDL({'quiet': True, 'no_warnings': True, 'socket_timeout': 30})
        if provider == 'Google Gemini':
            candidates = []
            if model_id != 'Auto-Detect Model Aktif':
                candidates.append(model_id)
            for fallback in ['gemini-2.5-flash', 'gemini-3-flash-preview', 'gemini-2.0-flash', 'gemini-flash-latest']:
                if fallback not in candidates:
                    candidates.append(fallback)

            payload = {
                'contents': [{'parts': [{'text': prompt}]}],
                'generationConfig': {'temperature': 0.4}
            }
            last_err = 'Model Gemini tidak ditemukan.'
            for m_name in candidates:
                for api_ver in ['v1beta', 'v1']:
                    endpoint = f'https://generativelanguage.googleapis.com/{api_ver}/models/{m_name}:generateContent?key={api_key}'
                    code, res_json = self.ydl_http_json(
                        ydl_net,
                        endpoint,
                        payload=payload,
                        headers={'Content-Type': 'application/json'}
                    )
                    if code == 200 and 'candidates' in res_json:
                        return res_json['candidates'][0]['content']['parts'][0]['text'].strip(), m_name
                    last_err = res_json.get('_http_error', f'HTTP {code}')
                    if code in (400, 401, 403) and 'API key' in last_err:
                        raise RuntimeError(last_err)

            live_models = self.discover_gemini_models(ydl_net, api_key)
            for m_name in live_models[:4]:
                endpoint = f'https://generativelanguage.googleapis.com/v1beta/models/{m_name}:generateContent?key={api_key}'
                code, res_json = self.ydl_http_json(
                    ydl_net,
                    endpoint,
                    payload=payload,
                    headers={'Content-Type': 'application/json'}
                )
                if code == 200 and 'candidates' in res_json:
                    return res_json['candidates'][0]['content']['parts'][0]['text'].strip(), m_name
                last_err = res_json.get('_http_error', f'HTTP {code}')

            raise RuntimeError(last_err)

        endpoint_map = {
            'Groq (Super Cepat)': 'https://api.groq.com/openai/v1/chat/completions',
            'OpenAI (ChatGPT)': 'https://api.openai.com/v1/chat/completions',
            'DeepSeek': 'https://api.deepseek.com/chat/completions',
            'OpenRouter': 'https://openrouter.ai/api/v1/chat/completions',
        }
        endpoint = endpoint_map.get(provider, 'https://api.openai.com/v1/chat/completions')
        payload = {
            'model': model_id,
            'messages': [
                {'role': 'system', 'content': 'Kamu editor video profesional. Balas HANYA JSON array valid tanpa markdown.'},
                {'role': 'user', 'content': prompt}
            ],
            'temperature': 0.4
        }
        headers = {
            'Content-Type': 'application/json',
            'Authorization': f'Bearer {api_key}',
            'User-Agent': 'YTClipperPro/2.5'
        }
        code, res_json = self.ydl_http_json(ydl_net, endpoint, payload=payload, headers=headers)
        if code != 200 or 'choices' not in res_json:
            raise RuntimeError(res_json.get('_http_error', f'HTTP {code}'))
        return res_json['choices'][0]['message']['content'].strip(), model_id

    def run_ai_pipeline(self, url, api_key, provider, model_id):
        try:
            title, duration, transcript, has_full_subs = self.fetch_transcript_text(url)
            dur_str = self.sec_to_mmss(duration)
            mode_note = 'transkrip' if has_full_subs else 'chapters & deskripsi'
            Clock.schedule_once(lambda dt: self.set_progress(60, f'[{provider}] Menganalisis {mode_note}...'))

            prompt = (
                f'Kamu adalah editor video profesional untuk YouTube Shorts, Reels, dan TikTok. '
                f'Berikut data video berjudul "{title}" (durasi {dur_str}):\n\n'
                f'{transcript}\n\n'
                f'Temukan 4 potongan segmen terbaik (durasi masing-masing 30-75 detik, pastikan timestamp tidak melebihi durasi total video) '
                f'yang terdiri dari kategori "VIRAL" (hook emosional/kontroversial/memancing rasa penasaran) dan "DAGING" (ilmu padat/langkah praktis). '
                f'Balas HANYA dalam format JSON array valid tanpa markdown dengan struktur persis:\n'
                f'[{{"type": "VIRAL", "title": "Judul Singkat Menarik", "start": "MM:SS", "end": "MM:SS", "reason": "Alasan singkat 1 kalimat"}}]'
            )

            raw_text, used_model = self.call_ai_provider(provider, model_id, api_key, prompt)
            raw_text = re.sub(r'^```(?:json)?\s*|\s*```$', '', raw_text, flags=re.MULTILINE).strip()
            match = re.search(r'\[.*\]', raw_text, flags=re.DOTALL)
            if match:
                raw_text = match.group(0)
            clips = json.loads(raw_text)
            if not isinstance(clips, list) or len(clips) == 0:
                raise RuntimeError('AI tidak mengembalikan daftar klip yang valid.')

            Clock.schedule_once(lambda dt: self.finish_ai_ui(clips, f'{provider} • {used_model}', has_full_subs))
        except Exception as e:
            err_clean = re.sub(r'\x1b\[[0-9;]*m', '', str(e))[:105]
            Clock.schedule_once(lambda dt: self.fail_ai_ui(f'Gagal AI: {err_clean}'))

    def fail_ai_ui(self, msg):
        self.is_busy = False
        self.btn_analyze_ai.disabled = False
        self.btn_analyze_ai.set_color((0.20, 0.22, 0.28, 1))
        self.btn_analyze_ai.text = 'ANALISIS MOMEN VIRAL & SUBTITLE (AI)'
        self.progress_bar.value = 0
        self.update_status(msg, True)

    def finish_ai_ui(self, clips, model_id, has_full_subs=True):
        try:
            self.is_busy = False
            self.btn_analyze_ai.disabled = False
            self.btn_analyze_ai.set_color((0.20, 0.22, 0.28, 1))
            self.btn_analyze_ai.text = 'ANALISIS ULANG MOMEN VIRAL & SUBTITLE (AI)'
            self.progress_bar.value = 100
            extra_info = '' if has_full_subs else ' (Mode Chapters/Deskripsi)'
            self.update_status(f'Selesai ({model_id}){extra_info}! Pilih klip di bawah.', False, is_success=True)

            self.ai_results_box.clear_widgets()
            for idx, clip in enumerate(clips[:6], start=1):
                if not isinstance(clip, dict):
                    continue
                c_type = str(clip.get('type', 'VIRAL')).upper()
                is_viral = 'VIRAL' in c_type
                c_title = str(clip.get('title', f'Klip #{idx}'))[:75]
                c_start = str(clip.get('start', '00:00'))
                c_end = str(clip.get('end', '00:45'))
                c_reason = str(clip.get('reason', ''))[:110]

                card = BoxLayout(
                    orientation='vertical',
                    padding=[dp(12), dp(10), dp(12), dp(10)],
                    spacing=dp(6),
                    size_hint_y=None,
                    height=dp(146)
                )
                with card.canvas.before:
                    Color(*(0.15, 0.09, 0.12, 1) if is_viral else (0.08, 0.14, 0.12, 1))
                    bg_r = RoundedRectangle(pos=card.pos, size=card.size, radius=[dp(12)])
                card.bind(pos=lambda inst, val, r=bg_r: setattr(r, 'pos', val))
                card.bind(size=lambda inst, val, r=bg_r: setattr(r, 'size', val))

                top_meta = BoxLayout(orientation='horizontal', size_hint_y=None, height=dp(20))
                badge_txt = 'VIRAL HOOK' if is_viral else 'ISI DAGING'
                badge_lbl = Label(
                    text=f'[b]{badge_txt}[/b]',
                    markup=True,
                    font_size='10.5sp',
                    color=(1.0, 0.42, 0.42, 1) if is_viral else (0.22, 0.88, 0.62, 1),
                    halign='left',
                    valign='middle'
                )
                badge_lbl.bind(size=badge_lbl.setter('text_size'))

                time_lbl = Label(
                    text=f'[b]{c_start} - {c_end}[/b]',
                    markup=True,
                    font_size='11sp',
                    color=(0.88, 0.90, 0.95, 1),
                    halign='right',
                    valign='middle'
                )
                time_lbl.bind(size=time_lbl.setter('text_size'))
                top_meta.add_widget(badge_lbl)
                top_meta.add_widget(time_lbl)
                card.add_widget(top_meta)

                title_lbl = Label(
                    text=f'[b]{c_title}[/b]',
                    markup=True,
                    font_size='12sp',
                    color=(0.96, 0.96, 0.99, 1),
                    size_hint_y=None,
                    height=dp(32),
                    halign='left',
                    valign='top'
                )
                title_lbl.bind(size=title_lbl.setter('text_size'))
                card.add_widget(title_lbl)

                reason_lbl = Label(
                    text=c_reason,
                    font_size='10.5sp',
                    color=(0.65, 0.68, 0.75, 1),
                    size_hint_y=None,
                    height=dp(30),
                    halign='left',
                    valign='top'
                )
                reason_lbl.bind(size=reason_lbl.setter('text_size'))
                card.add_widget(reason_lbl)

                action_grid = GridLayout(cols=2, spacing=dp(8), size_hint_y=None, height=dp(34))
                btn_edit = RoundedButton(text='EDIT DI MANUAL', font_size='10.5sp', bold=True, btn_color=(0.20, 0.20, 0.27, 1), radius=8)
                btn_edit.bind(on_press=lambda inst, s=c_start, e=c_end: self.send_to_manual(s, e))

                btn_verb = 'PROSES' if self.source_type == 'local' else 'UNDUH'
                btn_dl_clip = RoundedButton(
                    text=f'{btn_verb} KLIP #{idx}',
                    font_size='10.5sp',
                    bold=True,
                    btn_color=(0.90, 0.15, 0.22, 1) if is_viral else (0.04, 0.60, 0.42, 1),
                    radius=8
                )
                btn_dl_clip.bind(on_press=lambda inst, s=c_start, e=c_end, n=idx: self.trigger_download(s, e, f'AI_Klip_{n}_'))

                action_grid.add_widget(btn_edit)
                action_grid.add_widget(btn_dl_clip)
                card.add_widget(action_grid)
                self.ai_results_box.add_widget(card)
        except Exception as e:
            self.update_status(f'Error Render AI: {str(e)[:80]}', True)

    def send_to_manual(self, start, end):
        self.start_input.text = start
        self.end_input.text = end
        self.ai_prefill_lbl.text = 'Terisi dari AI'
        self.switch_mode('manual')
        self.update_status(f'Waktu {start} - {end} dimasukkan ke Mode Manual.', False, is_live=True)

    def log_to_ui(self, msg):
        Clock.schedule_once(lambda dt: self.set_live_text(msg))

    def set_live_text(self, text):
        if self.is_busy:
            self.status_label.text = text
            self.status_label.color = (0.40, 0.75, 1.0, 1)

    def progress_hook(self, d):
        # FIX v8: batalkan download yt-dlp dari progress hook — melempar
        # di sini membuat ydl.download() berhenti dan error-nya ditangkap
        # loop percobaan (lihat run_ytdlp).
        if getattr(self, '_cancel_event', None) is not None and self._cancel_event.is_set():
            raise RuntimeError('Dibatalkan oleh pengguna.')
        if d['status'] == 'downloading':
            pct_str = re.sub(r'\x1b\[[0-9;]*m', '', d.get('_percent_str', '0%')).strip()
            speed_str = re.sub(r'\x1b\[[0-9;]*m', '', d.get('_speed_str', '')).strip()
            dl_str = re.sub(r'\x1b\[[0-9;]*m', '', d.get('_downloaded_bytes_str', '')).strip()
            eta_str = re.sub(r'\x1b\[[0-9;]*m', '', d.get('_eta_str', '')).strip()
            try:
                pct_val = float(pct_str.replace('%', ''))
            except Exception:
                pct_val = 25
            Clock.schedule_once(lambda dt: self.set_progress(pct_val, f'Mengunduh segmen: {pct_str} ({speed_str})'))
            info_txt = ' • '.join([s for s in (dl_str, speed_str, (f'ETA {eta_str}' if eta_str else '')) if s])
            Clock.schedule_once(lambda dt, t=info_txt: self._set_progress_info(t))
        elif d['status'] == 'finished':
            Clock.schedule_once(lambda dt: self.set_progress(92, 'Menggabungkan & memproses media (FFmpeg)...'))

    # FIX v8: label info progress (ukuran/kecepatan/ETA) di tab Proses.
    def _set_progress_info(self, text):
        if hasattr(self, 'progress_info_lbl'):
            self.progress_info_lbl.text = text

    def set_progress(self, val, text):
        self.progress_bar.value = val
        self.status_label.text = text
        self.status_label.color = (0.40, 0.75, 1.0, 1)
        if hasattr(self, 'progress_pct_lbl'):
            self.progress_pct_lbl.text = f'{int(val)}%'

    def start_main_download(self, instance):
        start = self.start_input.text.strip()
        end = self.end_input.text.strip()
        self.trigger_download(start, end, '')

    def trigger_download(self, start, end, prefix):
        if self.is_busy:
            return

        if (start and not end) or (not start and end):
            self.update_status('Isi kedua waktu (Mulai & Selesai) atau kosongkan.', True)
            return

        is_cutting = bool(start and end)
        s_sec, e_sec = 0, 0
        if is_cutting:
            try:
                s_sec = self.time_to_sec(start)
                e_sec = self.time_to_sec(end)
                if e_sec <= s_sec:
                    self.update_status('Waktu Selesai harus lebih besar dari Mulai!', True)
                    return
            except Exception:
                self.update_status('Format waktu salah! Gunakan MM:SS (contoh 01:25).', True)
                return

        wm_cfg = (
            self.selected_wm_mode,
            self.selected_wm_pos,
            self.wm_text_input.text.strip(),
            self.wm_logo_path
        )

        if self.source_type == 'local':
            if not self.local_video_path or not os.path.isfile(self.local_video_path):
                self.update_status('Pilih file video lokal terlebih dahulu!', True)
                return
            self.is_busy = True
            self.dl_btn.disabled = True
            self.dl_btn.set_color((0.35, 0.35, 0.40, 1))
            self.dl_btn.text = 'SEDANG MEMPROSES VIDEO LOKAL...'
            self.progress_bar.value = 15
            # FIX v8: reset flag batal, aktifkan tombol BATALKAN, dan
            # pindah ke tab Proses supaya progress terlihat.
            if getattr(self, '_cancel_event', None) is not None:
                self._cancel_event.clear()
            if hasattr(self, 'cancel_btn'):
                self.cancel_btn.disabled = False
                self.cancel_btn.text = 'BATALKAN'
            self.switch_tab('proses')
            self.update_status('Memproses video lokal via FFmpeg (hemat RAM)...', False, is_live=True)
            threading.Thread(
                target=self.run_local_video_edit,
                args=(self.local_video_path, start, end, s_sec, e_sec, is_cutting, self.selected_format, self.selected_ratio, self.selected_sub_style, wm_cfg, prefix),
                daemon=True
            ).start()
            return

        url = self.url_input.text.strip()
        if not url:
            self.update_status('Masukkan tautan video YouTube dahulu!', True)
            return
        if not self.is_valid_youtube_url(url):
            self.update_status('Tautan tidak valid! Gunakan link youtube.com atau youtu.be.', True)
            return

        self.is_busy = True
        self.dl_btn.disabled = True
        self.dl_btn.set_color((0.35, 0.35, 0.40, 1))
        self.dl_btn.text = 'SEDANG MEMPROSES...'
        self.progress_bar.value = 10
        # FIX v8: reset flag batal, aktifkan tombol BATALKAN, dan pindah
        # ke tab Proses supaya progress terlihat.
        if getattr(self, '_cancel_event', None) is not None:
            self._cancel_event.clear()
        if hasattr(self, 'cancel_btn'):
            self.cancel_btn.disabled = False
            self.cancel_btn.text = 'BATALKAN'
        self.switch_tab('proses')
        self.update_status('Menghubungkan ke server YouTube (hemat kuota)...', False, is_live=True)

        threading.Thread(
            target=self.run_ytdlp,
            args=(url, start, end, s_sec, e_sec, is_cutting, self.selected_format, self.selected_ratio, self.selected_sub_style, wm_cfg, prefix),
            daemon=True
        ).start()

    def ffmpeg_has_ass(self):
        if not FFMPEG_BIN:
            return False
        if self._ffmpeg_ass_supported is not None:
            return self._ffmpeg_ass_supported
        try:
            proc = subprocess.run([FFMPEG_BIN, '-hide_banner', '-filters'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            out = (proc.stdout + proc.stderr).decode('utf-8', errors='ignore')
            self._ffmpeg_ass_supported = (' ass ' in out) or (' subtitles ' in out)
        except Exception:
            self._ffmpeg_ass_supported = False
        return self._ffmpeg_ass_supported

    def ffmpeg_has_drawtext(self):
        if not FFMPEG_BIN:
            return False
        if self._ffmpeg_drawtext_supported is not None:
            return self._ffmpeg_drawtext_supported
        try:
            proc = subprocess.run([FFMPEG_BIN, '-hide_banner', '-filters'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            out = (proc.stdout + proc.stderr).decode('utf-8', errors='ignore')
            self._ffmpeg_drawtext_supported = (' drawtext ' in out)
        except Exception:
            self._ffmpeg_drawtext_supported = False
        return self._ffmpeg_drawtext_supported

    def find_system_font(self):
        font_candidates = [
            '/system/fonts/Roboto-Bold.ttf',
            '/system/fonts/Roboto-Regular.ttf',
            '/system/fonts/NotoSans-Bold.ttf',
            '/system/fonts/DroidSans-Bold.ttf',
            '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',
            'C:/Windows/Fonts/arialbd.ttf',
        ]
        for fp in font_candidates:
            if os.path.isfile(fp):
                return fp
        return None

    def make_drawtext_font_opt(self):
        font_path = self.find_system_font()
        if not font_path:
            return ''
        escaped_fp = font_path.replace('\\', '/').replace(':', '\\:')
        return "fontfile='" + escaped_fp + "':"

    def escape_drawtext_str(self, txt):
        s = txt.replace('\\', '\\\\')
        s = s.replace(':', '\\:')
        s = s.replace("'", "\\'")
        s = s.replace('%', '\\%')
        s = s.replace(',', '\\,')
        s = s.replace('[', '\\[').replace(']', '\\]')
        return s

    def run_ffmpeg_encode(self, in_args, filter_args, map_args, final_path):
        if not FFMPEG_BIN:
            return False, 'Binary FFmpeg tidak tersedia di perangkat.'
        encoder_profiles = [
            ['-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '24', '-pix_fmt', 'yuv420p'],
            ['-c:v', 'mpeg4', '-q:v', '5', '-pix_fmt', 'yuv420p'],
        ]
        last_err = ''
        for v_opts in encoder_profiles:
            # FIX v8: jangan mulai encode kalau user sudah tekan BATALKAN.
            if getattr(self, '_cancel_event', None) is not None and self._cancel_event.is_set():
                self._remove_partial_output(final_path)
                return False, 'Dibatalkan oleh pengguna.'
            cmd = [
                FFMPEG_BIN, '-y',
                '-threads', '2',
                *in_args,
                *filter_args,
                *map_args,
                *v_opts,
                '-c:a', 'aac',
                '-b:a', '128k',
                '-movflags', '+faststart',
                final_path
            ]
            try:
                # FIX v8: pakai Popen + communicate(timeout) supaya proses
                # bisa dimatikan saat user membatalkan. subprocess.run
                # memblokir sampai selesai dan tidak bisa diinterupsi.
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                self._ffmpeg_proc = proc
                stderr_b = b''
                t_start = time.time()
                try:
                    while True:
                        try:
                            _, stderr_b = proc.communicate(timeout=1.0)
                            break
                        except subprocess.TimeoutExpired:
                            if getattr(self, '_cancel_event', None) is not None and self._cancel_event.is_set():
                                try:
                                    proc.terminate()
                                    proc.wait(timeout=5)
                                except Exception:
                                    try:
                                        proc.kill()
                                        proc.wait()
                                    except Exception:
                                        pass
                                self._remove_partial_output(final_path)
                                return False, 'Dibatalkan oleh pengguna.'
                            if time.time() - t_start > 600:
                                try:
                                    proc.kill()
                                    proc.wait()
                                except Exception:
                                    pass
                                raise subprocess.TimeoutExpired(cmd, 600)
                            continue
                finally:
                    self._ffmpeg_proc = None
                if proc.returncode == 0 and os.path.exists(final_path) and os.path.getsize(final_path) > 1024:
                    return True, ''
                err_text = (stderr_b or b'').decode('utf-8', errors='ignore')
                last_err = err_text[-180:]
                # FIX v8: simpan stderr LENGKAP untuk log diagnosa (ditulis
                # ke ytclipper_error.log saat render benar-benar gagal di
                # process_video_with_effects — bukan di sini, supaya
                # percobaan yang gagal lalu pulih (mis. ass -> drawtext)
                # tidak meninggalkan log "gagal" yang menyesatkan).
                if not hasattr(self, '_render_fail_stderrs'):
                    self._render_fail_stderrs = []
                self._render_fail_stderrs.append(err_text)
            except subprocess.TimeoutExpired:
                last_err = 'Render FFmpeg timeout (600 detik).'
                if not hasattr(self, '_render_fail_stderrs'):
                    self._render_fail_stderrs = []
                self._render_fail_stderrs.append(last_err)
            except Exception as e:
                last_err = str(e)
        return False, last_err

    @staticmethod
    def _remove_partial_output(path):
        """FIX v8 (best-effort): hapus file output setengah jadi saat encode
        dibatalkan, supaya tidak tertinggal file rusak di Download."""
        try:
            if path and os.path.exists(path):
                os.remove(path)
        except Exception:
            pass

    def _save_render_error_log(self, temp_dir):
        """FIX v8 (best-effort): tulis stderr LENGKAP kegagalan render ke
        ytclipper_error.log. Sebelumnya cuma 180 karakter terakhir stderr
        yang disimpan dan pesan UI cuma 42 karakter, jadi penyebab gagal
        (mis. filter tidak ada) tidak bisa dilacak dari HP."""
        try:
            errs = getattr(self, '_render_fail_stderrs', None) or []
            if not errs:
                return
            path = os.path.join(temp_dir, 'ytclipper_error.log')
            with open(path, 'w', encoding='utf-8') as lf:
                lf.write(f'Waktu: {time.strftime("%Y-%m-%d %H:%M:%S")}\nJenis: render FFmpeg gagal\n')
                for i, err in enumerate(errs):
                    lf.write(f'--- percobaan {i + 1} (stderr, {len(err)} karakter) ---\n{err}\n')
        except Exception:
            pass

    def fetch_timed_subtitles(self, url, offset_sec=0, end_sec=None):
        try:
            info = self._extract_yt_info_safe(url)
            track_url = self._pick_best_track(info)
            if not track_url:
                return []
            raw_data = self._fetch_single_subtitle_track(track_url)
            parsed = json.loads(raw_data)
        except Exception:
            return []

        events = parsed.get('events', [])
        raw_cues = []
        for idx, ev in enumerate(events):
            segs = ev.get('segs', [])
            txt = ''.join(s.get('utf8', '') for s in segs).replace('\n', ' ')
            txt = re.sub(r'\s+', ' ', txt).strip()
            if not txt:
                continue
            st = float(ev.get('tStartMs', 0)) / 1000.0
            dur = float(ev.get('dDurationMs', 2000)) / 1000.0
            en = st + max(0.4, dur)
            if idx + 1 < len(events):
                nxt_st = float(events[idx + 1].get('tStartMs', 0)) / 1000.0
                if nxt_st > st and en > nxt_st:
                    en = nxt_st
            raw_cues.append((st, en, txt))

        final_cues = []
        for st, en, txt in raw_cues:
            if end_sec is not None:
                if en <= offset_sec or st >= end_sec:
                    continue
                st = max(0.0, st - offset_sec)
                en = min(float(end_sec - offset_sec), en - offset_sec)
            if en - st < 0.25:
                continue

            words = txt.split(' ')
            if len(words) > 6:
                chunks = [' '.join(words[i:i + 5]) for i in range(0, len(words), 5)]
                step = (en - st) / len(chunks)
                for c_i, ch in enumerate(chunks):
                    final_cues.append((round(st + c_i * step, 2), round(st + (c_i + 1) * step, 2), ch))
            else:
                final_cues.append((round(st, 2), round(en, 2), txt))

        return final_cues

    def generate_local_subtitles_via_gemini(self, video_path, api_key, model_id, s_sec=0, e_sec=None):
        if not api_key or not FFMPEG_BIN:
            return []
        data_dir = self.user_data_dir if hasattr(self, 'user_data_dir') else '.'
        temp_audio = os.path.join(data_dir, f'_tmp_sub_audio_{int(time.time())}.mp3')
        try:
            trim_in = ['-ss', str(s_sec), '-t', str(max(1, e_sec - s_sec))] if (e_sec is not None and e_sec > s_sec) else []
            cmd = [
                FFMPEG_BIN, '-y', '-threads', '2',
                *trim_in,
                '-i', video_path,
                '-vn', '-ac', '1', '-ar', '16000', '-b:a', '24k',
                temp_audio
            ]
            proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if proc.returncode != 0 or not os.path.isfile(temp_audio):
                return []

            ydl_net = yt_dlp.YoutubeDL({'quiet': True, 'no_warnings': True, 'socket_timeout': 50})
            file_uri = self.upload_audio_to_gemini_files(ydl_net, api_key, temp_audio)
            prompt = (
                'Transkripsikan ucapan pada audio ini menjadi subtitle singkat (maksimal 5-6 kata per baris) dengan timestamp detik relatif mulai dari 0.0. '
                'Balas HANYA JSON array valid tanpa markdown dengan format: '
                '[{"start": 0.0, "end": 2.4, "text": "Teks subtitle"}]'
            )
            m_name = model_id if ('gemini' in model_id.lower()) else 'gemini-2.5-flash'
            endpoint = f'https://generativelanguage.googleapis.com/v1beta/models/{m_name}:generateContent?key={api_key}'
            payload = {
                'contents': [{
                    'parts': [
                        {'file_data': {'mime_type': 'audio/mp3', 'file_uri': file_uri}},
                        {'text': prompt}
                    ]
                }],
                'generationConfig': {'temperature': 0.2}
            }
            code, res_json = self.ydl_http_json(ydl_net, endpoint, payload=payload, headers={'Content-Type': 'application/json'})
            if code != 200 or 'candidates' not in res_json:
                return []
            raw = res_json['candidates'][0]['content']['parts'][0]['text'].strip()
            raw = re.sub(r'^```(?:json)?\s*|\s*```$', '', raw, flags=re.MULTILINE).strip()
            m_arr = re.search(r'\[.*\]', raw, flags=re.DOTALL)
            if m_arr:
                raw = m_arr.group(0)
            arr = json.loads(raw)
            cues = []
            for item in arr:
                st = float(item.get('start', 0))
                en = float(item.get('end', st + 1.5))
                tx = str(item.get('text', '')).strip()
                if tx and en > st:
                    cues.append((round(st, 2), round(en, 2), tx))
            return cues
        except Exception:
            return []
        finally:
            if os.path.exists(temp_audio):
                try:
                    os.remove(temp_audio)
                except Exception:
                    pass

    def fmt_srt_time(self, sec):
        ms = int(round((sec - int(sec)) * 1000))
        total = int(sec)
        return f'{total // 3600:02d}:{(total // 60) % 60:02d}:{total % 60:02d},{ms:03d}'

    def fmt_ass_time(self, sec):
        cs = int(round((sec - int(sec)) * 100))
        total = int(sec)
        return f'{total // 3600:d}:{(total // 60) % 60:02d}:{total % 60:02d}.{cs:02d}'

    def write_srt_file(self, cues, srt_path):
        lines = [f'{i}\n{self.fmt_srt_time(st)} --> {self.fmt_srt_time(en)}\n{txt}\n' for i, (st, en, txt) in enumerate(cues, 1)]
        with open(srt_path, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines))

    def write_ass_file(self, cues, ass_path, style_key, width, height):
        fsize = max(28, int(min(width, height) * 0.058))
        margin_v = int(height * 0.16)
        styles = {
            'viral_yellow': ('&H0000E6FF', '&H00000000', '&H80000000', -1, 1, 4, 2, True),
            'clean_white': ('&H00FFFFFF', '&H00101015', '&H80000000', 0, 1, 3, 1, False),
            'box_dark': ('&H00FFFFFF', '&H00000000', '&H38121218', -1, 3, 10, 0, False),
            'neon_cyber': ('&H00F2E15C', '&H00FF3D8B', '&H802A0845', -1, 1, 4, 2, True),
        }
        prim, outl, back, bold_flag, border_style, out_w, shad_w, upper = styles.get(style_key, styles['clean_white'])
        header = (
            '[Script Info]\nScriptType: v4.00+\n'
            f'PlayResX: {width}\nPlayResY: {height}\nWrapStyle: 0\n\n'
            '[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, '
            'Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, '
            'Alignment, MarginL, MarginR, MarginV, Encoding\n'
            f'Style: Default,Arial,{fsize},{prim},&H000000FF,{outl},{back},{bold_flag},0,0,0,100,100,0,0,'
            f'{border_style},{out_w},{shad_w},2,45,45,{margin_v},1\n\n'
            '[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n'
        )
        events_lines = []
        for st, en, txt in cues:
            disp = (txt.upper() if upper else txt).replace('\\', '').replace('{', '(').replace('}', ')')
            t_start = self.fmt_ass_time(st)
            t_end = self.fmt_ass_time(en)
            events_lines.append(f'Dialogue: 0,{t_start},{t_end},Default,,0,0,0,,{disp}')
        with open(ass_path, 'w', encoding='utf-8') as f:
            f.write(header + '\n'.join(events_lines) + '\n')

    def build_drawtext_subtitle_chain(self, cues, style_key, width, height):
        font_opt = self.make_drawtext_font_opt()
        fsize = max(22, int(min(width, height) * 0.048))
        y_expr = 'h*0.78-th/2'

        style_params = {
            'viral_yellow': ('fontcolor=0xFFE60D:borderw=4:bordercolor=black', True),
            'clean_white': ('fontcolor=white:borderw=3:bordercolor=0x101015', False),
            'box_dark': ('fontcolor=white:box=1:boxcolor=black@0.78:boxborderw=14:borderw=0', False),
            'neon_cyber': ('fontcolor=0x5CEBF5:borderw=4:bordercolor=0x8B3DFF', True),
        }
        s_opts, upper = style_params.get(style_key, style_params['clean_white'])
        filters = []
        for st, en, txt in cues[:25]:
            disp = txt.upper() if upper else txt
            esc = self.escape_drawtext_str(disp)
            filters.append(
                f"drawtext={font_opt}text='{esc}':fontsize={fsize}:{s_opts}:"
                f"x=(w-text_w)/2:y={y_expr}:enable='between(t,{st},{en})'"
            )
        return ','.join(filters)

    def _create_safe_core_label(self, text, font_size, fg_col, out_col, max_w=None):
        kwargs = {'text': text, 'font_size': font_size, 'bold': True, 'color': fg_col, 'halign': 'center'}
        if max_w is not None:
            kwargs['text_size'] = (max_w, None)
        try:
            lbl = CoreLabel(**kwargs, outline_width=3, outline_color=out_col)
            lbl.refresh()
            if lbl.texture:
                return lbl
        except Exception:
            pass
        lbl = CoreLabel(**kwargs)
        lbl.refresh()
        return lbl

    def render_watermark_png(self, wm_text, width, height, temp_dir, temp_tag):
        done_evt = threading.Event()
        result = []
        fsize = max(18, int(min(width, height) * 0.036))

        def _render_wm(dt):
            try:
                png_path = os.path.join(temp_dir, f'{temp_tag}wm_text.png')
                lbl = self._create_safe_core_label(wm_text, fsize, (1.0, 1.0, 1.0, 0.88), (0.0, 0.0, 0.0, 0.88))
                if lbl.texture:
                    lbl.texture.save(png_path, flipped=False)
                    result.append(png_path)
            except Exception:
                pass
            finally:
                done_evt.set()

        Clock.schedule_once(_render_wm)
        done_evt.wait(timeout=10.0)
        return result[0] if result else None

    def get_wm_overlay_expr(self, wm_pos):
        pos_map = {
            'top_left': 'x=24:y=24',
            'top_right': 'x=W-w-24:y=24',
            'bottom_left': 'x=24:y=H-h-24',
            'center': 'x=(W-w)/2:y=(H-h)/2',
        }
        return pos_map.get(wm_pos, 'x=W-w-24:y=24')

    def append_watermark_filter(self, in_args, fc_parts, last_v, wm_cfg, out_w, out_h, temp_dir, temp_tag):
        wm_mode, wm_pos, wm_text, wm_logo_path = wm_cfg
        overlay_xy = self.get_wm_overlay_expr(wm_pos)
        next_idx = sum(1 for a in in_args if a == '-i')

        if wm_mode == 'text' and wm_text:
            if self.ffmpeg_has_drawtext():
                font_opt = self.make_drawtext_font_opt()
                fsize = max(18, int(min(out_w, out_h) * 0.034))
                pos_dt = {
                    'top_left': 'x=24:y=24',
                    'top_right': 'x=w-text_w-24:y=24',
                    'bottom_left': 'x=24:y=h-text_h-24',
                    'center': 'x=(w-text_w)/2:y=(h-text_h)/2',
                }.get(wm_pos, 'x=w-text_w-24:y=24')
                esc = self.escape_drawtext_str(wm_text)
                fc_parts.append(
                    f"[{last_v}]drawtext={font_opt}text='{esc}':fontsize={fsize}:fontcolor=white@0.88:borderw=2:bordercolor=black@0.85:{pos_dt}[vwm]"
                )
                return 'vwm'

            wm_png = self.render_watermark_png(wm_text, out_w, out_h, temp_dir, temp_tag)
            if wm_png and os.path.exists(wm_png):
                in_args.extend(['-i', wm_png])
                fc_parts.append(f'[{last_v}][{next_idx}:v]overlay={overlay_xy}[vwm]')
                return 'vwm'
        elif wm_mode == 'logo' and wm_logo_path and os.path.isfile(wm_logo_path):
            in_args.extend(['-i', wm_logo_path])
            target_logo_w = max(56, (int(out_w * 0.20) // 2) * 2)
            fc_parts.append(f'[{next_idx}:v]scale={target_logo_w}:-2:flags=lanczos[wmlogo]')
            fc_parts.append(f'[{last_v}][wmlogo]overlay={overlay_xy}[vwm]')
            return 'vwm'
        return last_v

    def get_target_dimensions(self, fmt, ratio, src_w, src_h):
        base_short = 1080 if fmt == '1080p' else (480 if fmt == '480p' else 720)
        # FIX: 9:16 Blur di 1080p terlalu berat -> OOM / force close.
        # Paksa maks 720p untuk mode Blur saja; Crop tetap boleh 1080p.
        # (v8: boxblur sudah diganti scale, tapi batas ini tetap dipakai
        # supaya render dua jalur bg+fg tetap aman di RAM HP.)
        if ratio == '9:16_blur':
            base_short = min(base_short, 720)
        if ratio in ('9:16_blur', '9:16_crop'):
            w = base_short
            h = 1920 if base_short == 1080 else (854 if base_short == 480 else 1280)
            return w, h
        if ratio == '16:9':
            h = base_short
            w = 1920 if base_short == 1080 else (854 if base_short == 480 else 1280)
            return w, h
        w = src_w if (src_w and src_w % 2 == 0) else (src_w - 1 if src_w else 1280)
        h = src_h if (src_h and src_h % 2 == 0) else (src_h - 1 if src_h else 720)
        return max(320, w), max(320, h)

    def process_video_with_effects(self, downloaded_file, final_path, fmt, ratio, sub_style, cues, wm_cfg, is_cutting, s_sec, e_sec, src_w, src_h, temp_dir, temp_tag):
        # FIX: jangan panggil FFmpeg kalau binary-nya tidak lolos tes.
        # Caller akan menyelamatkan file mentah, bukan force close.
        if not FFMPEG_BIN or not _ffmpeg_works(FFMPEG_BIN):
            raise RuntimeError('FFmpeg tidak tersedia untuk render efek.')
        # FIX v8: batalkan render kalau user tekan BATALKAN.
        if getattr(self, '_cancel_event', None) is not None and self._cancel_event.is_set():
            raise RuntimeError('Dibatalkan oleh pengguna.')
        # FIX v6: lacak apakah subtitle benar-benar terbakar. Kalau filter
        # drawtext/ass tidak ada di FFmpeg HP, subtitle dilewati diam-diam
        # oleh kode lama — sekarang dicatat di sini supaya pesan selesai
        # jujur ("(Tanpa subtitle)") dan ada peringatan di log.
        self._last_sub_burned = False
        # FIX v8: reset penampung stderr gagal untuk render ini.
        self._render_fail_stderrs = []
        out_w, out_h = self.get_target_dimensions(fmt, ratio, src_w, src_h)
        trim_args = ['-ss', str(s_sec), '-t', str(max(1, e_sec - s_sec))] if is_cutting else []

        # FIX v8: boxblur TIDAK ADA di FFmpeg HP. Build v6.1 tidak memakai
        # --enable-gpl, jadi configure menonaktifkan boxblur_filter
        # (bukti build log: "Disabled boxblur_filter because not all
        # dependencies are satisfied: gpl"). Mode Blur/16:9 selalu gagal
        # render di HP karena filter itu — sedangkan Crop (tanpa boxblur)
        # berhasil. Itu penyebab gagal 23:00 WIB, bukan teks subtitle
        # (92 cue sudah terbukti lolos rantai drawtext secara lokal).
        # Pengganti: blur latar via scale kecil-besar (downscale ke ~1/12
        # lalu upscale kembali, cuma pakai filter scale yang pasti ada).
        # Hasilnya latar halus/blur dan jauh lebih ringan dari boxblur
        # (hemat RAM/CPU). Scale yang menentukan ketajaman (crop +
        # foreground) pakai flags=lanczos supaya hasil upscale 9:16
        # setajam YouTube; scaler default bilinear terlalu lembut.
        # Langkah blur sengaja tetap bilinear (halus).
        if ratio == '9:16_blur':
            base_chain = (
                f'[0:v]scale={out_w}:{out_h}:flags=lanczos:force_original_aspect_ratio=increase,crop={out_w}:{out_h},scale=trunc(iw/12/2)*2:trunc(ih/12/2)*2,scale={out_w}:{out_h}[bg];'
                f'[0:v]scale={out_w}:{out_h}:flags=lanczos:force_original_aspect_ratio=decrease[fg];'
                f'[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1'
            )
        elif ratio == '9:16_crop':
            base_chain = f'[0:v]scale={out_w}:{out_h}:flags=lanczos:force_original_aspect_ratio=increase,crop={out_w}:{out_h},setsar=1'
        elif ratio == '16:9':
            base_chain = (
                f'[0:v]scale={out_w}:{out_h}:flags=lanczos:force_original_aspect_ratio=increase,crop={out_w}:{out_h},scale=trunc(iw/12/2)*2:trunc(ih/12/2)*2,scale={out_w}:{out_h}[bg];'
                f'[0:v]scale={out_w}:{out_h}:flags=lanczos:force_original_aspect_ratio=decrease[fg];'
                f'[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1'
            )
        else:
            base_chain = '[0:v]scale=trunc(iw/2)*2:trunc(ih/2)*2,setsar=1'

        has_cues = (sub_style != 'none') and bool(cues)

        if has_cues and self.ffmpeg_has_ass():
            ass_path = os.path.join(temp_dir, f'{temp_tag}burn.ass')
            self.write_ass_file(cues, ass_path, sub_style, out_w, out_h)
            esc_ass = ass_path.replace('\\', '/').replace(':', '\\:')
            in_args = [*trim_args, '-i', downloaded_file]
            fc_parts = [f"{base_chain},ass='{esc_ass}'[vsub]"]
            final_v = self.append_watermark_filter(in_args, fc_parts, 'vsub', wm_cfg, out_w, out_h, temp_dir, temp_tag)
            ok, _ = self.run_ffmpeg_encode(
                in_args,
                ['-filter_complex', ';'.join(fc_parts)],
                ['-map', f'[{final_v}]', '-map', '0:a?'],
                final_path
            )
            if ok:
                self._last_sub_burned = True
                return f'{out_w}x{out_h} MP4'

        if has_cues and self.ffmpeg_has_drawtext():
            dt_chain = self.build_drawtext_subtitle_chain(cues, sub_style, out_w, out_h)
            if dt_chain:
                in_args = [*trim_args, '-i', downloaded_file]
                fc_parts = [f'{base_chain},{dt_chain}[vsub]']
                final_v = self.append_watermark_filter(in_args, fc_parts, 'vsub', wm_cfg, out_w, out_h, temp_dir, temp_tag)
                ok, _ = self.run_ffmpeg_encode(
                    in_args,
                    ['-filter_complex', ';'.join(fc_parts)],
                    ['-map', f'[{final_v}]', '-map', '0:a?'],
                    final_path
                )
                if ok:
                    self._last_sub_burned = True
                    return f'{out_w}x{out_h} MP4'

        # FIX v6: sampai di sini berarti subtitle tidak terbakar (filter
        # ass/drawtext tidak ada, atau render-nya gagal). Jangan diam-diam:
        # beri peringatan di log supaya Yusuf tahu kenapa videonya tanpa teks.
        if has_cues:
            self.log_to_ui('Peringatan: subtitle tidak masuk ke video — filter drawtext/ass tidak tersedia di FFmpeg HP ini.')
        in_args = [*trim_args, '-i', downloaded_file]
        fc_parts = [f'{base_chain}[vbase]']
        final_v = self.append_watermark_filter(in_args, fc_parts, 'vbase', wm_cfg, out_w, out_h, temp_dir, temp_tag)
        ok, err_detail = self.run_ffmpeg_encode(
            in_args,
            ['-filter_complex', ';'.join(fc_parts)],
            ['-map', f'[{final_v}]', '-map', '0:a?'],
            final_path
        )
        if not ok:
            # FIX v8: tulis stderr LENGKAP ke ytclipper_error.log sebelum
            # raise, supaya penyebab gagal bisa dibaca di HP.
            self._save_render_error_log(temp_dir)
            raise RuntimeError(f'Render FFmpeg gagal: {err_detail[:75]}')
        return f'{out_w}x{out_h} MP4'

    def run_local_video_edit(self, video_path, start, end, s_sec, e_sec, is_cutting, fmt, ratio, sub_style, wm_cfg, prefix):
        base_dir = '/storage/emulated/0/Download/YTClipper' if platform == 'android' else os.path.expanduser('~/Downloads/YTClipper')
        os.makedirs(base_dir, exist_ok=True)
        temp_tag = f'_tmp_{int(time.time())}_'

        try:
            if not FFMPEG_BIN:
                raise RuntimeError('FFmpeg tidak tersedia untuk memproses video lokal.')

            src_w, src_h, _ = self.probe_local_video_info(video_path)
            base_title = os.path.splitext(os.path.basename(video_path))[0]
            clean_s = start.replace(':', '')
            clean_e = end.replace(':', '')
            cut_suffix = f'_{clean_s}-{clean_e}' if is_cutting else ''
            wm_mode, _, wm_text, wm_logo_path = wm_cfg
            has_wm = (wm_mode == 'text' and bool(wm_text)) or (wm_mode == 'logo' and bool(wm_logo_path) and os.path.isfile(wm_logo_path))

            sub_cues = []
            if sub_style != 'none' and fmt != 'm4a':
                if self.local_srt_path and os.path.isfile(self.local_srt_path):
                    self.log_to_ui('Membaca subtitle dari file .srt lokal...')
                    sub_cues = self.parse_srt_file(self.local_srt_path, s_sec if is_cutting else 0, e_sec if is_cutting else None)
                elif self.cached_local_video_for_cues == video_path and self.cached_local_sub_cues:
                    self.log_to_ui('Menggunakan subtitle hasil analisis AI...')
                    for st, en, tx in self.cached_local_sub_cues:
                        if is_cutting:
                            if en <= s_sec or st >= e_sec:
                                continue
                            st = max(0.0, st - s_sec)
                            en = min(float(e_sec - s_sec), en - s_sec)
                        if en - st >= 0.2:
                            sub_cues.append((round(st, 2), round(en, 2), tx))
                else:
                    api_key = self.api_key_input.text.strip()
                    if api_key:
                        self.log_to_ui('Membuat subtitle otomatis via Gemini AI...')
                        sub_cues = self.generate_local_subtitles_via_gemini(
                            video_path, api_key, self.get_active_model(),
                            s_sec if is_cutting else 0,
                            e_sec if is_cutting else None
                        )
                    else:
                        self.log_to_ui('Tanpa file .srt & API Key kosong, memproses tanpa subtitle...')

            Clock.schedule_once(lambda dt: self.set_progress(45, 'Merender potongan & efek video lokal...'))

            if fmt == 'm4a':
                desired_name = f'{prefix}{base_title} [M4A]{cut_suffix}.m4a'
                final_path = self.make_unique_path(base_dir, desired_name)
                trim_args = ['-ss', str(s_sec), '-t', str(max(1, e_sec - s_sec))] if is_cutting else []
                cmd = [FFMPEG_BIN, '-y', '-threads', '2', *trim_args, '-i', video_path, '-vn', '-c:a', 'aac', '-b:a', '192k', final_path]
                proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                if proc.returncode != 0 or not os.path.exists(final_path):
                    raise RuntimeError('Gagal mengekstrak audio M4A dari video lokal.')
                if sub_cues:
                    self.write_srt_file(sub_cues, os.path.splitext(final_path)[0] + '.srt')
                # FIX v8: batal saat ekstraksi audio selesai — jangan laporkan
                # sukses; hapus output (best-effort).
                if getattr(self, '_cancel_event', None) is not None and self._cancel_event.is_set():
                    try:
                        os.remove(final_path)
                    except Exception:
                        pass
                    Clock.schedule_once(lambda dt: self.finish_ui('Dibatalkan oleh pengguna.', False, 0))
                    return
                saved_name = os.path.basename(final_path)
                Clock.schedule_once(lambda dt: self.finish_ui(f'Selesai (Audio M4A): {saved_name[:34]}', False, 100))
                return

            res_tag = f'[{fmt.upper()}]'
            ratio_clean = ratio.replace(':', 'x').upper()
            ratio_tag = '' if ratio == 'asli' else f' [{ratio_clean}]'
            sub_tag = ' [SUB]' if sub_cues else ''
            wm_tag = ' [WM]' if has_wm else ''

            if ratio == 'asli' and not sub_cues and not has_wm and is_cutting:
                desired_name = f'{prefix}{base_title} [CLIP]{cut_suffix}.mp4'
                final_path = self.make_unique_path(base_dir, desired_name)
                cmd = [
                    FFMPEG_BIN, '-y',
                    '-ss', str(s_sec),
                    '-t', str(max(1, e_sec - s_sec)),
                    '-i', video_path,
                    '-c', 'copy',
                    '-avoid_negative_ts', 'make_zero',
                    final_path
                ]
                proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                if proc.returncode == 0 and os.path.exists(final_path) and os.path.getsize(final_path) > 1024:
                    saved_name = os.path.basename(final_path)
                    Clock.schedule_once(lambda dt: self.finish_ui(f'Selesai potong cepat: {saved_name[:34]}', False, 100))
                    return

            desired_name = f'{prefix}{base_title} {res_tag}{ratio_tag}{sub_tag}{wm_tag}{cut_suffix}.mp4'
            final_path = self.make_unique_path(base_dir, desired_name)
            actual_res = self.process_video_with_effects(
                video_path, final_path, fmt, ratio, sub_style, sub_cues, wm_cfg,
                is_cutting, s_sec, e_sec, src_w, src_h, base_dir, temp_tag
            )
            if sub_cues:
                self.write_srt_file(sub_cues, os.path.splitext(final_path)[0] + '.srt')

            saved_name = os.path.basename(final_path)
            no_sub_note = ' (Tanpa subtitle)' if (sub_style != 'none' and (not sub_cues or not getattr(self, '_last_sub_burned', False))) else ''
            Clock.schedule_once(lambda dt: self.finish_ui(f'Selesai ({actual_res}){no_sub_note}: {saved_name[:32]}', False, 100))
        except Exception as e:
            # FIX v8: pembatalan bukan error — laporkan "Dibatalkan".
            if getattr(self, '_cancel_event', None) is not None and self._cancel_event.is_set():
                Clock.schedule_once(lambda dt: self.finish_ui('Dibatalkan oleh pengguna.', False, 0))
            else:
                err_clean = re.sub(r'\x1b\[[0-9;]*m', '', str(e))[:105]
                Clock.schedule_once(lambda dt: self.finish_ui(f'Gagal Video Lokal: {err_clean}', True, 0))
        finally:
            for f in os.listdir(base_dir):
                if f.startswith(temp_tag):
                    try:
                        os.remove(os.path.join(base_dir, f))
                    except Exception:
                        pass

    def run_ytdlp(self, url, start, end, s_sec, e_sec, is_cutting, fmt, ratio, sub_style, wm_cfg, prefix):
        global FFMPEG_BIN
        if not FFMPEG_BIN:
            FFMPEG_BIN = resolve_ffmpeg_binary()
        # FIX: tes ulang — kalau binary rusak (mis. binary Linux di Android),
        # paksa None supaya yt-dlp pakai format file-tunggal, bukan bv*+ba
        # yang akan abort dengan 'ffmpeg is not installed'.
        if FFMPEG_BIN and not _ffmpeg_works(FFMPEG_BIN):
            FFMPEG_BIN = None
        if not FFMPEG_BIN:
            # FIX v3: jangan diam-diam turunkan resolusi. User pilih 720p/
            # 1080p, tapi tanpa FFmpeg yt-dlp cuma bisa ambil file tunggal
            # (max 360p di YouTube) — beri tahu SEBELUM download dimulai.
            if fmt in ('720p', '1080p'):
                self.log_to_ui('FFmpeg tidak terdeteksi — %s butuh FFmpeg untuk gabung video+audio. Download akan turun ke 360p file tunggal.' % (fmt,))
            else:
                self.log_to_ui('FFmpeg tidak terdeteksi — download file tunggal (tanpa merge).')

        # FIX v7: FFmpeg baru (OpenSSL) mencari CA di OPENSSLDIR bawaan
        # (/tmp/ffmpeg-deps/ssl) yang TIDAK ADA di HP, jadi https gagal:
        # download per-klip (FFmpegFD) selalu gagal lalu jatuh ke
        # download penuh + potong lokal (lambat). Arahkan OpenSSL ke
        # CA sistem Android yang sudah ada di HP. Variabel ini diwariskan
        # ke subprocess ffmpeg (yt-dlp FFmpegFD), jadi cukup di-set di
        # proses aplikasi sebelum download.
        try:
            _ca_dir = '/system/etc/security/cacerts'
            if os.path.isdir(_ca_dir) and os.listdir(_ca_dir):
                os.environ['SSL_CERT_DIR'] = _ca_dir
                _diag_log('v7 SSL_CERT_DIR=%s' % (_ca_dir,))
            else:
                _diag_log('v7 CA dir tidak ada/kosong: %s' % (_ca_dir,))
        except Exception as _e:
            _diag_log('v7 set SSL_CERT_DIR gagal: %r' % (_e,))

        # FIX v4: yt-dlp punya cek FFmpeg sendiri untuk download klip
        # (download_ranges = "partially") yang TIDAK melihat
        # ydl_opts['ffmpeg_location']. FFmpegFD.available() membuat
        # FFmpegPostProcessor() TANPA downloader, jadi ia hanya membaca
        # ContextVar FFmpegPostProcessor._ffmpeg_location — kalau kosong,
        # ia cari 'ffmpeg' di PATH, yang tidak ada di Android. Hasilnya:
        # status app "FFmpeg Aktif" tapi yt-dlp abort dengan "You have
        # requested downloading the video partially, but ffmpeg is not
        # installed". (Kode yt-dlp sendiri mengakui ini: "Fixme: This may
        # be wrong when --ffmpeg-location is used".)
        # Set ContextVar di thread ini — thread yang sama dengan
        # extract_info — supaya cek itu melihat binary kita. Kalau tetap
        # False, jangan pakai download_ranges: download video penuh lalu
        # potong lokal dengan FFmpeg app (need_ffmpeg_trim sudah
        # menangani itu di bawah).
        ytdlp_sees_ffmpeg = False
        if FFMPEG_BIN:
            try:
                from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor as _FFPP
                _FFPP._ffmpeg_location.set(FFMPEG_BIN)
                try:
                    from yt_dlp.downloader.external import FFmpegFD as _FFD
                    ytdlp_sees_ffmpeg = bool(_FFD.available())
                except Exception as _e:
                    _diag_log('cek FFmpegFD.available() gagal: %r' % (_e,))
                _diag_log('v4 ContextVar=%s FFmpegFD.available()=%s' % (FFMPEG_BIN, ytdlp_sees_ffmpeg))
            except Exception as _e:
                _diag_log('set FFmpegPostProcessor._ffmpeg_location gagal: %r' % (_e,))
            # FIX v6: download_ranges dipakai lagi, tapi dengan pengaman
            # dua fase (lihat loop di bawah). Fase 1 hemat kuota via
            # FFmpegFD — butuh ffmpeg bernetwork (build.yml v6: openssl).
            # Kalau ffmpeg HP masih yang lama (tanpa network), fase 1
            # gagal dan fase 2 mengambil alih: download penuh + potong
            # lokal (perilaku v5). Pesan di bawah hanya muncul kalau
            # fase 2 benar-benar dipakai.

        base_dir = '/storage/emulated/0/Download/YTClipper' if platform == 'android' else os.path.expanduser('~/Downloads/YTClipper')
        os.makedirs(base_dir, exist_ok=True)

        wm_mode, wm_pos, wm_text, wm_logo_path = wm_cfg
        has_wm = (wm_mode == 'text' and bool(wm_text)) or (wm_mode == 'logo' and bool(wm_logo_path) and os.path.isfile(wm_logo_path))

        temp_tag = f'_tmp_{int(time.time())}_'
        res_tag = f'[{fmt.upper()}]'
        ratio_clean = ratio.replace(':', 'x').upper()
        ratio_tag = '' if (ratio == 'asli' or fmt == 'm4a') else f' [{ratio_clean}]'
        sub_tag = ''
        wm_tag = '' if (not has_wm or fmt == 'm4a') else ' [WM]'

        sub_cues = []
        if sub_style != 'none':
            self.log_to_ui('Mengecek ketersediaan subtitle video...')
            sub_cues = self.fetch_timed_subtitles(url, s_sec if is_cutting else 0, e_sec if is_cutting else None)
            if sub_cues:
                sub_tag = '' if fmt == 'm4a' else ' [SUB]'
                self.log_to_ui(f'Subtitle ditemukan ({len(sub_cues)} baris)...')
            else:
                self.log_to_ui('Video tanpa subtitle, mengunduh video tanpa teks...')

        if fmt == 'm4a':
            fmt_str = 'ba[ext=m4a]/ba/b'
            fmt_sort = ['acodec:m4a', 'abr']
        else:
            target_res = '1080' if fmt == '1080p' else ('480' if fmt == '480p' else '720')
            if FFMPEG_BIN:
                fmt_str = 'bv*+ba/b'
            else:
                fmt_str = 'b[ext=mp4]/b'
            fmt_sort = [f'res:{target_res}', 'vcodec:h264', 'acodec:m4a', 'ext:mp4:m4a']

        client_profiles = [
            ['tv_embedded', 'android', 'ios'],
            ['visionos', 'mweb'],
            None
        ]

        downloaded_file = None
        src_w, src_h = 0, 0
        actual_res_label = 'Audio M4A' if fmt == 'm4a' else fmt.upper()
        last_error = None
        already_cut_by_ydl = False

        # FIX v7: target tinggi (px) untuk perbandingan resolusi.
        _target_h = 0 if fmt == 'm4a' else {'1080p': 1080, '480p': 480}.get(fmt, 720)

        # FIX v6: dua fase dalam satu loop. Fase 1 (hemat kuota): download
        # per-klip via download_ranges di semua jalur — butuh ffmpeg
        # bernetwork (build.yml v6: openssl). Fase 2 (pengaman, perilaku
        # v5): kalau semua jalur gagal di fase 1 (mis. ffmpeg lama tanpa
        # network), ulangi TANPA ranges: download penuh lalu potong lokal.
        _n_profiles = len(client_profiles)
        _attempt_plan = ([(True, c) for c in client_profiles] + [(False, c) for c in client_profiles] if is_cutting else [(False, c) for c in client_profiles])
        for _attempt_no, (use_ranges, clients) in enumerate(_attempt_plan):
            # FIX v8: berhenti sebelum percobaan berikutnya kalau dibatalkan.
            if getattr(self, '_cancel_event', None) is not None and self._cancel_event.is_set():
                last_error = RuntimeError('Dibatalkan oleh pengguna.')
                break
            _phase_idx = _attempt_no % _n_profiles
            ydl_opts = {
                'outtmpl': os.path.join(base_dir, f'{temp_tag}%(title).50s.%(ext)s'),
                'noplaylist': True,
                'overwrites': True,
                'socket_timeout': 25,
                'retries': 3,
                'format': fmt_str,
                'format_sort': fmt_sort,
                'logger': LiveLogger(self.log_to_ui),
                'noprogress': False,
                'progress_hooks': [self.progress_hook],
            }
            if FFMPEG_BIN:
                ydl_opts['ffmpeg_location'] = os.path.dirname(FFMPEG_BIN) if os.path.basename(FFMPEG_BIN) == 'ffmpeg' else FFMPEG_BIN
                if fmt != 'm4a':
                    ydl_opts['merge_output_format'] = 'mp4'
                if use_ranges and ytdlp_sees_ffmpeg:
                    ydl_opts['download_ranges'] = download_range_func(None, [(s_sec, e_sec)])
                    ydl_opts['force_keyframes_at_cuts'] = True
            if clients is not None:
                ydl_opts['extractor_args'] = {'youtube': {'player_client': clients}}

            try:
                if _attempt_no == _n_profiles and is_cutting:
                    self.log_to_ui('Download per-klip gagal — coba download penuh lalu potong lokal.')
                if _phase_idx > 0:
                    self.log_to_ui(f'Mencoba jalur alternatif YouTube (#{_phase_idx + 1})...')
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    # FIX v7: cek resolusi SEBELUM download. extract_info
                    # tanpa download tidak buang kuota, tapi info['height']
                    # sudah berisi tinggi format yang TERPILIH (terbukti:
                    # profil tv_embedded+android+ios -> 360p, visionos+
                    # mweb/default -> 720p untuk video yang sama). Kalau
                    # profil ini cuma kasih 360p padahal user pilih 720p,
                    # lewati ke profil berikutnya; percobaan TERAKHIR
                    # selalu di-download (fallback terbaik yang ada).
                    info = ydl.extract_info(url, download=False)
                    if fmt != 'm4a' and info:
                        src_w = info.get('width') or 0
                        src_h = info.get('height') or 0
                        if src_w and src_h:
                            actual_res_label = f'{src_w}x{src_h} MP4'
                    if fmt != 'm4a' and info and src_h and _target_h and src_h < _target_h and _attempt_no < len(_attempt_plan) - 1:
                        self.log_to_ui(f'Jalur ini cuma {src_h}p (target {_target_h}p) — coba jalur lain...')
                        _diag_log('v7 skip resolusi %dp < target %dp (profil %s, ranges=%s)' % (src_h, _target_h, clients, use_ranges))
                        continue
                    ydl.download([url])
                    downloaded_file = ydl.prepare_filename(info)
                    if fmt != 'm4a' and not downloaded_file.endswith('.mp4') and os.path.exists(os.path.splitext(downloaded_file)[0] + '.mp4'):
                        downloaded_file = os.path.splitext(downloaded_file)[0] + '.mp4'
                # FIX v6: sudah dipotong yt-dlp hanya kalau fase ranges
                # yang berhasil (use_ranges + ytdlp_sees_ffmpeg). Kalau
                # fase penuh yang berhasil, need_ffmpeg_trim di bawah
                # yang memotong lokal dengan FFmpeg app.
                if use_ranges and ytdlp_sees_ffmpeg and is_cutting:
                    already_cut_by_ydl = True
                last_error = None
                break
            except Exception as e:
                last_error = e
                # FIX v8: jangan coba jalur berikutnya kalau dibatalkan.
                if getattr(self, '_cancel_event', None) is not None and self._cancel_event.is_set():
                    break
                for f in os.listdir(base_dir):
                    if f.startswith(temp_tag) or f.endswith('.part') or f.endswith('.ytdl'):
                        try:
                            os.remove(os.path.join(base_dir, f))
                        except Exception:
                            pass

        if last_error is not None:
            # FIX v8: pembatalan bukan error — laporkan "Dibatalkan", jangan
            # tulis error log dan jangan tampilkan "Gagal".
            if getattr(self, '_cancel_event', None) is not None and self._cancel_event.is_set():
                Clock.schedule_once(lambda dt: self.finish_ui('Dibatalkan oleh pengguna.', False, 0))
                return
            err_clean = re.sub(r'\x1b\[[0-9;]*m', '', str(last_error))
            err_clean = err_clean.replace("HTTPSConnection(host='www.youtube.com', port=443): ", '')
            # FIX: simpan error LENGKAP ke file, jangan cuma 105 karakter di layar
            try:
                with open(os.path.join(base_dir, 'ytclipper_error.log'), 'w', encoding='utf-8') as lf:
                    lf.write(f'URL: {url}\nFFMPEG_BIN: {FFMPEG_BIN}\nFormat: {fmt_str}\nError:\n{err_clean}\n')
            except Exception:
                pass
            Clock.schedule_once(lambda dt: self.finish_ui(f'Gagal: {err_clean[:105]}', True, 0))
            return

        # FIX v3: nama file jangan bohong — kalau yang ke-download nyatanya
        # 360p padahal user pilih 720p, tag-nya jadi [360P], bukan [720P].
        # (Pesan selesai sudah pakai actual_res_label dari lebar/tinggi
        # asli, jadi tidak pernah dilabel 720p kalau nyatanya 360p.)
        if fmt != 'm4a' and src_h:
            target_h = {'1080p': 1080, '480p': 480}.get(fmt, 720)
            if src_h != target_h:
                res_tag = '[%sP]' % (src_h,)

        try:
            if not downloaded_file or not os.path.exists(downloaded_file):
                candidates = [os.path.join(base_dir, f) for f in os.listdir(base_dir) if f.startswith(temp_tag)]
                if candidates:
                    downloaded_file = candidates[0]

            raw_name = os.path.basename(downloaded_file)
            if raw_name.startswith(temp_tag):
                raw_name = raw_name[len(temp_tag):]
            base_title = os.path.splitext(raw_name)[0]
            clean_s = start.replace(':', '')
            clean_e = end.replace(':', '')
            cut_suffix = f'_{clean_s}-{clean_e}' if is_cutting else ''
            need_ffmpeg_trim = is_cutting and not already_cut_by_ydl

            if fmt == 'm4a':
                self.log_to_ui('Mengonversi ke audio murni M4A...')
                desired_name = f'{prefix}{base_title} {res_tag}{cut_suffix}.m4a'
                final_path = self.make_unique_path(base_dir, desired_name)

                if FFMPEG_BIN:
                    trim_args = ['-ss', str(s_sec), '-to', str(e_sec)] if need_ffmpeg_trim else []
                    is_already_m4a = downloaded_file.lower().endswith('.m4a')
                    audio_codec_args = ['-c:a', 'copy'] if is_already_m4a else ['-c:a', 'aac', '-b:a', '192k']

                    cmd = [FFMPEG_BIN, '-y', *trim_args, '-i', downloaded_file, '-vn', *audio_codec_args, final_path]
                    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                    if proc.returncode != 0 or not os.path.exists(final_path):
                        cmd_fallback = [FFMPEG_BIN, '-y', *trim_args, '-i', downloaded_file, '-vn', '-c:a', 'aac', '-b:a', '192k', final_path]
                        proc = subprocess.run(cmd_fallback, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                        if proc.returncode != 0 or not os.path.exists(final_path):
                            shutil.move(downloaded_file, final_path)
                else:
                    shutil.move(downloaded_file, final_path)

                if sub_cues:
                    self.write_srt_file(sub_cues, os.path.splitext(final_path)[0] + '.srt')

            elif ratio != 'asli' or bool(sub_cues) or has_wm:
                self.log_to_ui('Merender rasio, subtitle & watermark via FFmpeg...')
                desired_name = f'{prefix}{base_title} {res_tag}{ratio_tag}{sub_tag}{wm_tag}{cut_suffix}.mp4'
                final_path = self.make_unique_path(base_dir, desired_name)
                try:
                    actual_res_label = self.process_video_with_effects(
                        downloaded_file, final_path, fmt, ratio, sub_style, sub_cues, wm_cfg,
                        need_ffmpeg_trim, s_sec, e_sec, src_w, src_h, base_dir, temp_tag
                    )
                except Exception as render_err:
                    # FIX v8: kalau dibatalkan, jangan selamatkan klip mentah
                    # sebagai "selesai" — laporkan batal; file temp dibersihkan
                    # oleh blok finally di bawah.
                    if getattr(self, '_cancel_event', None) is not None and self._cancel_event.is_set():
                        Clock.schedule_once(lambda dt: self.finish_ui('Dibatalkan oleh pengguna.', False, 0))
                        return
                    actual_ext = os.path.splitext(downloaded_file)[1] or '.mp4'
                    rescue_name = f'{prefix}{base_title} {res_tag}{cut_suffix} [RAW]{actual_ext}'
                    final_path = self.make_unique_path(base_dir, rescue_name)
                    shutil.move(downloaded_file, final_path)
                    saved_name = os.path.basename(final_path)
                    err_short = str(render_err)[:42]
                    Clock.schedule_once(
                        lambda dt: self.finish_ui(
                            f'Klip mentah disimpan ({saved_name[:28]}), efek dilewati: {err_short}',
                            False,
                            100
                        )
                    )
                    return

            elif need_ffmpeg_trim:
                self.log_to_ui(f'Memotong klip lokal {start} - {end}...')
                actual_ext = os.path.splitext(downloaded_file)[1] or '.mp4'
                desired_name = f'{prefix}{base_title} {res_tag}{cut_suffix}{actual_ext}'
                final_path = self.make_unique_path(base_dir, desired_name)

                if FFMPEG_BIN:
                    cmd = [
                        FFMPEG_BIN, '-y',
                        '-ss', str(s_sec),
                        '-to', str(e_sec),
                        '-i', downloaded_file,
                        '-c', 'copy',
                        '-avoid_negative_ts', 'make_zero',
                        final_path
                    ]
                    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                    if proc.returncode != 0 or not os.path.exists(final_path):
                        shutil.move(downloaded_file, final_path)
                else:
                    shutil.move(downloaded_file, final_path)
            else:
                actual_ext = os.path.splitext(downloaded_file)[1] or '.mp4'
                desired_name = f'{prefix}{base_title} {res_tag}{cut_suffix}{actual_ext}'
                final_path = self.make_unique_path(base_dir, desired_name)
                shutil.move(downloaded_file, final_path)

            saved_name = os.path.basename(final_path)
            no_sub_note = ' (Tanpa subtitle)' if (sub_style != 'none' and fmt != 'm4a' and (not sub_cues or not getattr(self, '_last_sub_burned', False))) else ''
            Clock.schedule_once(lambda dt: self.finish_ui(f'Selesai ({actual_res_label}){no_sub_note}: {saved_name[:34]}', False, 100))
        except Exception as e:
            err_clean = re.sub(r'\x1b\[[0-9;]*m', '', str(e))[:105]
            Clock.schedule_once(lambda dt: self.finish_ui(f'Gagal: {err_clean}', True, 0))
        finally:
            for f in os.listdir(base_dir):
                if f.startswith(temp_tag):
                    try:
                        os.remove(os.path.join(base_dir, f))
                    except Exception:
                        pass

    def update_status(self, msg, is_error, is_live=False, is_success=False):
        self.status_label.text = msg
        if is_error:
            self.status_label.color = (1.0, 0.35, 0.38, 1)
        elif is_success:
            self.status_label.color = (0.25, 0.92, 0.48, 1)
        elif is_live:
            self.status_label.color = (0.40, 0.75, 1.0, 1)
        else:
            self.status_label.color = (0.75, 0.78, 0.85, 1)

    def finish_ui(self, msg, is_error, prog_val=0):
        self.is_busy = False
        self.dl_btn.disabled = False
        self.dl_btn.set_color((0.90, 0.15, 0.22, 1))
        self.dl_btn.text = 'PROSES & POTONG VIDEO LOKAL' if self.source_type == 'local' else 'MULAI UNDUH SEKARANG'
        self.progress_bar.value = prog_val
        # FIX v8: reset label persen/info dan tombol batal (tombol mulai
        # kembali aktif setelah selesai ATAU batal).
        if hasattr(self, 'progress_pct_lbl'):
            self.progress_pct_lbl.text = f'{int(prog_val)}%'
        if hasattr(self, 'progress_info_lbl'):
            self.progress_info_lbl.text = ''
        if hasattr(self, 'cancel_btn'):
            self.cancel_btn.disabled = True
            self.cancel_btn.text = 'BATALKAN'
        self.update_status(msg, is_error, is_success=not is_error)


if __name__ == '__main__':
    YTClipperProAI().run()
