import json
import os
import re
import sys
import threading

if sys.stdout is None:
    sys.stdout = open(os.devnull, 'w')
if sys.stderr is None:
    sys.stderr = open(os.devnull, 'w')

from kivy.app import App
from kivy.clock import Clock
from kivy.core.clipboard import Clipboard
from kivy.core.window import Window
from kivy.graphics import Color, Line, RoundedRectangle
from kivy.metrics import dp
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

Window.clearcolor = (0.06, 0.06, 0.08, 1)


class LiveLogger:
    def __init__(self, cb):
        self.cb = cb

    def debug(self, msg):
        if '[download]' in msg or '[Merger]' in msg or 'ffmpeg' in msg.lower():
            clean = re.sub(r'\x1b\[[0-9;]*m', '', msg).strip()
            if clean:
                self.cb(clean[:60])

    def info(self, msg):
        clean = re.sub(r'\x1b\[[0-9;]*m', '', msg).strip()
        if clean:
            self.cb(clean[:60])

    def warning(self, msg):
        pass

    def error(self, msg):
        clean = re.sub(r'\x1b\[[0-9;]*m', '', msg).strip()
        if clean:
            self.cb(f'Error: {clean[:60]}')


class ModernCard(BoxLayout):
    def __init__(self, bg_color=(0.11, 0.11, 0.14, 1), border_color=(0.22, 0.22, 0.28, 0.7), **kwargs):
        super().__init__(**kwargs)
        self.orientation = 'vertical'
        self.padding = [dp(14), dp(12), dp(14), dp(12)]
        self.spacing = dp(10)
        self.size_hint_y = None
        self.bind(minimum_height=self.setter('height'))
        with self.canvas.before:
            Color(*bg_color)
            self.rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(14)])
            Color(*border_color)
            self.border = Line(rounded_rectangle=(self.x, self.y, self.width, self.height, dp(14)), width=1.1)
        self.bind(pos=self.update_gfx, size=self.update_gfx)

    def update_gfx(self, *args):
        self.rect.pos = self.pos
        self.rect.size = self.size
        self.border.rounded_rectangle = (self.x, self.y, self.width, self.height, dp(14))


class RoundedButton(Button):
    def __init__(self, btn_color=(0.88, 0.16, 0.22, 1), radius=12, **kwargs):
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
        self.padding = [dp(12), dp(13), dp(12), dp(10)]


class YTClipperPro(App):
    def build(self):
        self.selected_format = '1080p'
        self.current_mode = 'manual'
        self.format_buttons = {}
        self.config_path = self.get_safe_config_path()
        self.saved_cfg = self.load_config()

        if platform == 'android':
            try:
                from android.permissions import Permission, request_permissions
                request_permissions([
                    Permission.INTERNET,
                    Permission.WRITE_EXTERNAL_STORAGE,
                    Permission.READ_EXTERNAL_STORAGE,
                ])
            except Exception:
                pass

        root = ScrollView(do_scroll_x=False)
        main_box = BoxLayout(
            orientation='vertical',
            padding=[dp(14), dp(18), dp(14), dp(28)],
            spacing=dp(12),
            size_hint_y=None,
        )
        main_box.bind(minimum_height=main_box.setter('height'))

        # --- HEADER ---
        header = BoxLayout(orientation='vertical', size_hint_y=None, height=dp(54), spacing=dp(2))
        title_lbl = Label(
            text='[b][color=#ff3344]YT[/color] CLIPPER PRO [color=#a855f7]+ AI[/color][/b]',
            markup=True,
            font_size='22sp',
            halign='left',
            valign='middle',
        )
        title_lbl.bind(size=title_lbl.setter('text_size'))
        sub_lbl = Label(
            text='Unduh Full HD, Potong Manual, & Auto-Clip Viral AI',
            font_size='12sp',
            color=(0.60, 0.62, 0.68, 1),
            halign='left',
            valign='middle',
        )
        sub_lbl.bind(size=sub_lbl.setter('text_size'))
        header.add_widget(title_lbl)
        header.add_widget(sub_lbl)
        main_box.add_widget(header)

        # --- KARTU 1: TAUTAN VIDEO ---
        card_url = ModernCard()
        card_url.add_widget(self.make_lbl('[b]TAUTAN VIDEO YOUTUBE[/b]', 11, (0.75, 0.77, 0.82, 1), 18, True))
        self.url_input = StyledInput(hint_text='https://youtu.be/...')
        card_url.add_widget(self.url_input)

        btn_row = BoxLayout(orientation='horizontal', spacing=dp(10), size_hint_y=None, height=dp(40))
        btn_paste = RoundedButton(text='TEMPEL LINK', font_size='12sp', bold=True, btn_color=(0.20, 0.22, 0.28, 1), radius=10)
        btn_paste.bind(on_press=self.paste_url)
        btn_clear = RoundedButton(text='HAPUS', font_size='12sp', bold=True, btn_color=(0.18, 0.18, 0.22, 1), radius=10, size_hint_x=0.42)
        btn_clear.bind(on_press=self.clear_inputs)
        btn_row.add_widget(btn_paste)
        btn_row.add_widget(btn_clear)
        card_url.add_widget(btn_row)
        main_box.add_widget(card_url)

        # --- KARTU 2: FORMAT & RESOLUSI ---
        card_fmt = ModernCard()
        card_fmt.add_widget(self.make_lbl('[b]FORMAT & RESOLUSI UNDUHAN[/b]', 11, (0.75, 0.77, 0.82, 1), 18, True))
        fmt_grid = GridLayout(cols=2, spacing=dp(8), size_hint_y=None, height=dp(88))
        options = [
            ('1080p', 'MP4 • 1080p FHD'),
            ('720p', 'MP4 • 720p HD'),
            ('480p', 'MP4 • 480p Hemat'),
            ('m4a', 'M4A • Audio Jernih'),
        ]
        for key, txt in options:
            btn = RoundedButton(
                text=txt,
                font_size='12sp',
                bold=True,
                btn_color=(0.88, 0.16, 0.22, 1) if key == self.selected_format else (0.17, 0.18, 0.23, 1),
                radius=10,
            )
            btn.bind(on_press=lambda inst, k=key: self.select_format(k))
            self.format_buttons[key] = btn
            fmt_grid.add_widget(btn)
        card_fmt.add_widget(fmt_grid)
        main_box.add_widget(card_fmt)

        # --- NAVIGASI SWITCH MODE (MANUAL/FULL VS AI OTOMATIS) ---
        mode_bar = BoxLayout(orientation='horizontal', spacing=dp(8), size_hint_y=None, height=dp(44))
        self.btn_tab_manual = RoundedButton(
            text='MANUAL / FULL',
            font_size='12sp',
            bold=True,
            btn_color=(0.88, 0.16, 0.22, 1),
            radius=11,
        )
        self.btn_tab_manual.bind(on_press=lambda inst: self.switch_mode('manual'))

        self.btn_tab_ai = RoundedButton(
            text='AI OTOMATIS (VIRAL)',
            font_size='12sp',
            bold=True,
            btn_color=(0.17, 0.18, 0.23, 1),
            radius=11,
        )
        self.btn_tab_ai.bind(on_press=lambda inst: self.switch_mode('ai'))

        mode_bar.add_widget(self.btn_tab_manual)
        mode_bar.add_widget(self.btn_tab_ai)
        main_box.add_widget(mode_bar)

        # --- CONTAINER KONTEN DINAMIS ---
        self.mode_container = BoxLayout(orientation='vertical', size_hint_y=None, spacing=dp(12))
        self.mode_container.bind(minimum_height=self.mode_container.setter('height'))
        main_box.add_widget(self.mode_container)

        # ==================== VIEW 1: MANUAL & FULL VIDEO ====================
        self.view_manual = BoxLayout(orientation='vertical', size_hint_y=None, spacing=dp(12))
        self.view_manual.bind(minimum_height=self.view_manual.setter('height'))

        card_time = ModernCard()
        card_time.add_widget(self.make_lbl('[b]POTONG DURASI MANUAL (OPSIONAL)[/b]', 11, (0.75, 0.77, 0.82, 1), 18, True))
        time_grid = GridLayout(cols=2, spacing=dp(10), size_hint_y=None, height=dp(72))

        start_col = BoxLayout(orientation='vertical', spacing=dp(4))
        start_col.add_widget(self.make_lbl('Mulai (MM:SS)', 11, (0.60, 0.62, 0.68, 1), 16))
        self.start_input = StyledInput(hint_text='00:00')
        start_col.add_widget(self.start_input)

        end_col = BoxLayout(orientation='vertical', spacing=dp(4))
        end_col.add_widget(self.make_lbl('Selesai (MM:SS)', 11, (0.60, 0.62, 0.68, 1), 16))
        self.end_input = StyledInput(hint_text='01:30')
        end_col.add_widget(self.end_input)

        time_grid.add_widget(start_col)
        time_grid.add_widget(end_col)
        card_time.add_widget(time_grid)
        card_time.add_widget(self.make_lbl('Kosongkan kedua waktu jika ingin mengunduh Full Video.', 11, (0.52, 0.54, 0.60, 1), 16))
        self.view_manual.add_widget(card_time)

        self.dl_btn = RoundedButton(
            text='MULAI UNDUH SEKARANG',
            font_size='14sp',
            bold=True,
            btn_color=(0.90, 0.15, 0.22, 1),
            radius=13,
            size_hint_y=None,
            height=dp(52),
        )
        self.dl_btn.bind(on_press=self.start_manual_download)
        self.view_manual.add_widget(self.dl_btn)

        # ==================== VIEW 2: AI OTOMATIS (VIRAL & DAGING) ====================
        self.view_ai = BoxLayout(orientation='vertical', size_hint_y=None, spacing=dp(12))
        self.view_ai.bind(minimum_height=self.view_ai.setter('height'))

        card_ai_cfg = ModernCard(bg_color=(0.12, 0.10, 0.17, 1), border_color=(0.48, 0.26, 0.72, 0.7))
        card_ai_cfg.add_widget(self.make_lbl('[b][color=#c084fc]OTAK AI • PENCARI VIRAL & DAGING[/color][/b]', 11, (0.85, 0.75, 0.98, 1), 18, True))

        card_ai_cfg.add_widget(self.make_lbl('Pilih Otak Model Gemini:', 11, (0.68, 0.66, 0.75, 1), 16))
        self.model_spinner = Spinner(
            text=self.saved_cfg.get('model_choice', 'gemini-3.8-flash'),
            values=(
                'gemini-3.8-flash',
                'gemini-3.0-pro',
                'gemini-2.5-flash',
                'gemini-2.5-pro',
                'Custom Model ID...',
            ),
            size_hint_y=None,
            height=dp(44),
            background_normal='',
            background_color=(0.18, 0.16, 0.25, 1),
            color=(0.95, 0.95, 0.98, 1),
            font_size='13sp',
        )
        self.model_spinner.bind(text=self.on_model_spinner_change)
        card_ai_cfg.add_widget(self.model_spinner)

        self.custom_model_input = StyledInput(
            text=self.saved_cfg.get('custom_model_id', ''),
            hint_text='Ketik ID model (contoh: gemini-2.5-flash)',
        )
        if self.model_spinner.text != 'Custom Model ID...':
            self.custom_model_input.height = 0
            self.custom_model_input.opacity = 0
            self.custom_model_input.disabled = True
        card_ai_cfg.add_widget(self.custom_model_input)

        api_row = BoxLayout(orientation='horizontal', spacing=dp(8), size_hint_y=None, height=dp(48))
        self.api_input = StyledInput(
            text=self.saved_cfg.get('api_key', ''),
            hint_text='Tempel Gemini API Key...',
            password=True,
            size_hint_x=0.68,
        )
        btn_save_api = RoundedButton(
            text='SIMPAN',
            font_size='12sp',
            bold=True,
            btn_color=(0.24, 0.22, 0.34, 1),
            radius=10,
            size_hint_x=0.32,
        )
        btn_save_api.bind(on_press=self.save_ai_settings)
        api_row.add_widget(self.api_input)
        api_row.add_widget(btn_save_api)
        card_ai_cfg.add_widget(api_row)

        card_ai_cfg.add_widget(self.make_lbl(
            'Hemat Kuota: Analisis hanya membaca teks transkrip (~25 KB), belum mengunduh video.',
            11,
            (0.45, 0.85, 0.65, 1),
            28,
        ))

        self.btn_analyze = RoundedButton(
            text='ANALISIS MOMEN VIRAL & DAGING',
            font_size='13sp',
            bold=True,
            btn_color=(0.56, 0.22, 0.86, 1),
            radius=12,
            size_hint_y=None,
            height=dp(48),
        )
        self.btn_analyze.bind(on_press=self.start_ai_analysis)
        card_ai_cfg.add_widget(self.btn_analyze)
        self.view_ai.add_widget(card_ai_cfg)

        self.ai_results_box = BoxLayout(orientation='vertical', size_hint_y=None, spacing=dp(10))
        self.ai_results_box.bind(minimum_height=self.ai_results_box.setter('height'))
        self.view_ai.add_widget(self.ai_results_box)

        self.mode_container.add_widget(self.view_manual)

        # --- KARTU STATUS & PROGRESS BAR BAWAH ---
        card_status = ModernCard(bg_color=(0.09, 0.09, 0.12, 1))
        self.progress_bar = ProgressBar(max=100, value=0, size_hint_y=None, height=dp(10))
        card_status.add_widget(self.progress_bar)
        self.status_label = Label(
            text='Siap. Hasil tersimpan di folder Download/YTClipper.',
            font_size='12sp',
            color=(0.75, 0.78, 0.85, 1),
            size_hint_y=None,
            height=dp(44),
            halign='center',
            valign='middle',
        )
        self.status_label.bind(size=self.status_label.setter('text_size'))
        card_status.add_widget(self.status_label)
        main_box.add_widget(card_status)

        root.add_widget(main_box)
        return root

    # ==================== HELPER UI & CONFIG ====================
    def get_safe_config_path(self):
        if platform == 'android':
            base = '/storage/emulated/0/Download/YTClipper'
            try:
                os.makedirs(base, exist_ok=True)
                return os.path.join(base, '.ai_config.json')
            except Exception:
                return os.path.join(os.path.expanduser('~'), 'ai_config.json')
        return os.path.join(os.path.expanduser('~'), '.ytclipper_ai_config.json')

    def make_lbl(self, text, size, color, height, markup=False):
        lbl = Label(
            text=text,
            markup=markup,
            font_size=f'{size}sp',
            color=color,
            size_hint_y=None,
            height=dp(height),
            halign='left',
            valign='middle',
        )
        lbl.bind(size=lbl.setter('text_size'))
        return lbl

    def load_config(self):
        try:
            if os.path.exists(self.config_path):
                with open(self.config_path, 'r', encoding='utf-8') as f:
                    return json.load(f)
        except Exception:
            pass
        return {}

    def save_ai_settings(self, instance=None):
        data = {
            'api_key': self.api_input.text.strip(),
            'model_choice': self.model_spinner.text,
            'custom_model_id': self.custom_model_input.text.strip(),
        }
        try:
            os.makedirs(os.path.dirname(self.config_path), exist_ok=True)
            with open(self.config_path, 'w', encoding='utf-8') as f:
                json.dump(data, f)
            if instance is not None:
                self.update_status('Pengaturan API Key & Otak Model tersimpan.', False)
        except Exception:
            if instance is not None:
                self.update_status('Gagal menyimpan pengaturan AI.', True)

    def get_active_model_id(self):
        choice = self.model_spinner.text
        if choice == 'Custom Model ID...':
            custom = self.custom_model_input.text.strip()
            return custom if custom else 'gemini-3.8-flash'
        return choice

    def on_model_spinner_change(self, spinner, text):
        if text == 'Custom Model ID...':
            self.custom_model_input.height = dp(48)
            self.custom_model_input.opacity = 1
            self.custom_model_input.disabled = False
        else:
            self.custom_model_input.height = 0
            self.custom_model_input.opacity = 0
            self.custom_model_input.disabled = True
        self.save_ai_settings()

    def switch_mode(self, mode):
        if self.current_mode == mode:
            return
        self.current_mode = mode
        self.mode_container.clear_widgets()
        if mode == 'manual':
            self.btn_tab_manual.set_color((0.88, 0.16, 0.22, 1))
            self.btn_tab_ai.set_color((0.17, 0.18, 0.23, 1))
            self.mode_container.add_widget(self.view_manual)
        else:
            self.btn_tab_manual.set_color((0.17, 0.18, 0.23, 1))
            self.btn_tab_ai.set_color((0.56, 0.22, 0.86, 1))
            self.mode_container.add_widget(self.view_ai)

    def paste_url(self, instance):
        try:
            clip = Clipboard.paste()
            if clip:
                self.url_input.text = clip.strip()
                self.update_status('Tautan berhasil ditempel.', False)
        except Exception:
            self.update_status('Gagal membaca clipboard.', True)

    def clear_inputs(self, instance):
        self.url_input.text = ''
        self.start_input.text = ''
        self.end_input.text = ''
        self.ai_results_box.clear_widgets()
        self.progress_bar.value = 0
        self.update_status('Kolom dibersihkan. Siap digunakan.', False)

    def select_format(self, key):
        self.selected_format = key
        for k, btn in self.format_buttons.items():
            btn.set_color((0.88, 0.16, 0.22, 1) if k == key else (0.17, 0.18, 0.23, 1))

    def time_to_sec(self, t_str):
        parts = [int(p) for p in t_str.strip().split(':')]
        if len(parts) == 2:
            return parts[0] * 60 + parts[1]
        if len(parts) == 3:
            return parts[0] * 3600 + parts[1] * 60 + parts[2]
        return int(parts[0])

    # ==================== LOG & PROGRESS ====================
    def log_to_ui(self, msg):
        Clock.schedule_once(lambda dt: self.set_live_text(msg))

    def set_live_text(self, text):
        self.status_label.text = text
        self.status_label.color = (0.40, 0.75, 1.0, 1)

    def progress_hook(self, d):
        if d['status'] == 'downloading':
            pct_str = re.sub(r'\x1b\[[0-9;]*m', '', d.get('_percent_str', '0%')).strip()
            speed_str = re.sub(r'\x1b\[[0-9;]*m', '', d.get('_speed_str', '')).strip()
            try:
                pct_val = float(pct_str.replace('%', ''))
            except Exception:
                pct_val = 25
            Clock.schedule_once(lambda dt: self.set_progress(pct_val, f'Mengunduh: {pct_str} ({speed_str})'))
        elif d['status'] == 'finished':
            Clock.schedule_once(lambda dt: self.set_progress(92, 'Menggabungkan HD Video + Audio (FFmpeg)...'))

    def set_progress(self, val, text):
        self.progress_bar.value = val
        self.status_label.text = text
        self.status_label.color = (0.40, 0.75, 1.0, 1)

    def set_busy_state(self, is_busy, btn_label='MULAI UNDUH SEKARANG'):
        self.dl_btn.disabled = is_busy
        self.btn_analyze.disabled = is_busy
        if is_busy:
            self.dl_btn.set_color((0.35, 0.35, 0.40, 1))
            self.dl_btn.text = btn_label
        else:
            self.dl_btn.set_color((0.90, 0.15, 0.22, 1))
            self.dl_btn.text = 'MULAI UNDUH SEKARANG'

    def update_status(self, msg, is_error):
        self.status_label.text = msg
        self.status_label.color = (1.0, 0.35, 0.38, 1) if is_error else (0.75, 0.78, 0.85, 1)

    def finish_ui(self, msg, is_error, prog_val=0):
        self.set_busy_state(False)
        self.progress_bar.value = prog_val
        self.status_label.text = msg
        self.status_label.color = (1.0, 0.35, 0.38, 1) if is_error else (0.25, 0.92, 0.48, 1)

    # ==================== EKSEKUSI DOWNLOAD & CUT (HD/FHD TAJAM) ====================
    def start_manual_download(self, instance):
        url = self.url_input.text.strip()
        start = self.start_input.text.strip()
        end = self.end_input.text.strip()
        if not url:
            self.update_status('Masukkan tautan video YouTube dahulu!', True)
            return
        if (start and not end) or (not start and end):
            self.update_status('Isi kedua waktu (Mulai & Selesai) atau kosongkan.', True)
            return

        suffix = f'CLIP_{start.replace(":", "-")}_{end.replace(":", "-")}_{self.selected_format}' if (start and end) else f'FULL_{self.selected_format}'
        self.set_busy_state(True, 'SEDANG MEMPROSES...')
        self.progress_bar.value = 10
        self.update_status(f'Mengambil stream {self.selected_format.upper()} terbaik...', False)
        threading.Thread(
            target=self.run_ytdlp,
            args=(url, start, end, self.selected_format, suffix),
            daemon=True,
        ).start()

    def start_ai_clip_download(self, url, start, end, clip_idx, clip_title):
        if not url:
            self.update_status('Tautan video kosong!', True)
            return
        safe_title = re.sub(r'[^a-zA-Z0-9_-]+', '_', clip_title)[:25].strip('_')
        suffix = f'AI_Clip{clip_idx}_{safe_title}_{self.selected_format}'
        self.set_busy_state(True, f'MENGUNDUH KLIP #{clip_idx}...')
        self.progress_bar.value = 12
        self.update_status(f'Memotong & mengunduh Klip #{clip_idx} ({self.selected_format.upper()})...', False)
        threading.Thread(
            target=self.run_ytdlp,
            args=(url, start, end, self.selected_format, suffix),
            daemon=True,
        ).start()

    def run_ytdlp(self, url, start, end, fmt, file_suffix='FULL'):
        base_dir = (
            '/storage/emulated/0/Download/YTClipper'
            if platform == 'android'
            else os.path.expanduser('~/Downloads/YTClipper')
        )
        os.makedirs(base_dir, exist_ok=True)
        ydl_opts = {
            'outtmpl': os.path.join(base_dir, f'%(title)s_{file_suffix}.%(ext)s'),
            'noplaylist': True,
            'socket_timeout': 25,
            'retries': 4,
            'extractor_args': {'youtube': {'player_client': ['ios', 'android']}},
            'logger': LiveLogger(self.log_to_ui),
            'noprogress': False,
            'progress_hooks': [self.progress_hook],
        }

        if fmt == 'm4a':
            ydl_opts['format'] = 'bestaudio[ext=m4a]/bestaudio/best'
            ydl_opts['postprocessors'] = [{'key': 'FFmpegExtractAudio', 'preferredcodec': 'm4a'}]
        else:
            target_res = {'1080p': 1080, '720p': 720, '480p': 480}.get(fmt, 1080)
            # Sintaks standar yt-dlp + format_sort res: agar otomatis memilih FHD/HD tajam (baik vertikal Shorts maupun horizontal)
            ydl_opts['format'] = 'bestvideo+bestaudio/best'
            ydl_opts['format_sort'] = [
                f'res:{target_res}',
                'vcodec:h264',
                'acodec:m4a',
                'ext:mp4:m4a',
            ]
            ydl_opts['merge_output_format'] = 'mp4'

        if start and end:
            try:
                s_sec = self.time_to_sec(start)
                e_sec = self.time_to_sec(end)
                if e_sec <= s_sec:
                    Clock.schedule_once(lambda dt: self.finish_ui('Waktu Selesai harus lebih besar dari Mulai!', True))
                    return
                self.log_to_ui(f'Memotong segmen {start} - {end} via FFmpeg...')
                ydl_opts['download_ranges'] = lambda info_dict, ydl: [{'start_time': s_sec, 'end_time': e_sec}]
                ydl_opts['force_keyframes_at_cuts'] = True
            except Exception:
                Clock.schedule_once(lambda dt: self.finish_ui('Format waktu salah! Gunakan MM:SS (01:25).', True))
                return

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([url])
            Clock.schedule_once(lambda dt: self.finish_ui(f'Selesai ({fmt.upper()})! Cek Download/YTClipper.', False, 100))
        except Exception as e:
            err_clean = re.sub(r'\x1b\[[0-9;]*m', '', str(e))[:100]
            Clock.schedule_once(lambda dt: self.finish_ui(f'Gagal: {err_clean}', True, 0))

    # ==================== HELPER HTTP AMAN (ANTI 'str' object has no attribute 'write') ====================
    def safe_http_fetch(self, ydl, url, payload_dict=None):
        try:
            if payload_dict is not None:
                req = yt_dlp.networking.Request(
                    url,
                    data=json.dumps(payload_dict).encode('utf-8'),
                    headers={'Content-Type': 'application/json'},
                )
            else:
                req = yt_dlp.networking.Request(url)

            res = ydl.urlopen(req)
            if isinstance(res, str):
                return res
            if isinstance(res, bytes):
                return res.decode('utf-8', errors='replace')
            raw = res.read()
            return raw.decode('utf-8', errors='replace') if isinstance(raw, bytes) else str(raw)
        except Exception as e1:
            if hasattr(e1, 'response') and e1.response is not None:
                try:
                    err_body = e1.response.read()
                    if isinstance(err_body, bytes):
                        err_body = err_body.decode('utf-8', errors='replace')
                    return err_body
                except Exception:
                    pass

            import ssl
            import urllib.error
            import urllib.request

            ctx = ssl._create_unverified_context()
            if payload_dict is not None:
                u_req = urllib.request.Request(
                    url,
                    data=json.dumps(payload_dict).encode('utf-8'),
                    headers={'Content-Type': 'application/json'},
                    method='POST',
                )
            else:
                u_req = urllib.request.Request(url, method='GET')

            try:
                with urllib.request.urlopen(u_req, context=ctx, timeout=30) as resp:
                    return resp.read().decode('utf-8', errors='replace')
            except urllib.error.HTTPError as he:
                return he.read().decode('utf-8', errors='replace')

    # ==================== OTAK AI (ZERO-DOWNLOAD TRANSCRIPT ANALYZER) ====================
    def start_ai_analysis(self, instance):
        url = self.url_input.text.strip()
        api_key = self.api_input.text.strip()
        model_id = self.get_active_model_id()

        if not url:
            self.update_status('Tempel tautan video YouTube dahulu!', True)
            return
        if not api_key:
            self.update_status('Masukkan Gemini API Key terlebih dahulu!', True)
            return

        self.save_ai_settings()
        self.ai_results_box.clear_widgets()
        self.set_busy_state(True)
        self.progress_bar.value = 25
        self.update_status('Mengambil teks transkrip (Zero-Download, hemat kuota)...', False)

        threading.Thread(
            target=self.run_ai_analyzer,
            args=(url, api_key, model_id),
            daemon=True,
        ).start()

    def run_ai_analyzer(self, url, api_key, model_id):
        try:
            ydl_opts = {
                'skip_download': True,
                'writesubtitles': True,
                'writeautomaticsub': True,
                'subtitleslangs': ['id', 'en'],
                'extractor_args': {'youtube': {'player_client': ['ios', 'android']}},
                'quiet': True,
            }
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=False)
                judul = info.get('title', 'Video YouTube')
                subs = info.get('subtitles') or info.get('automatic_captions') or {}
                sub_list = subs.get('id') or subs.get('en')

                if not sub_list:
                    Clock.schedule_once(
                        lambda dt: self.finish_ui('Video ini tidak memiliki subtitle/transkrip.', True, 0)
                    )
                    return

                sub_url = next((s['url'] for s in sub_list if s.get('ext') == 'json3'), sub_list[0]['url'])
                sub_raw = self.safe_http_fetch(ydl, sub_url)
                sub_data = json.loads(sub_raw)

                baris = []
                for event in sub_data.get('events', []):
                    if 'segs' in event and 'tStartMs' in event:
                        detik = int(event['tStartMs'] / 1000)
                        teks = ''.join(seg.get('utf8', '') for seg in event['segs']).strip()
                        if teks:
                            m, s = divmod(detik, 60)
                            baris.append(f'[{m:02d}:{s:02d}] {teks}')

                transkrip = '\n'.join(baris)
                if not transkrip.strip():
                    Clock.schedule_once(lambda dt: self.finish_ui('Isi transkrip kosong.', True, 0))
                    return

                Clock.schedule_once(
                    lambda dt: self.set_progress(65, f'Otak {model_id} sedang memilih momen Viral & Daging...')
                )

                endpoint = f'https://generativelanguage.googleapis.com/v1beta/models/{model_id}:generateContent?key={api_key}'
                prompt = f"""
                Kamu adalah editor konten Shorts/Reels profesional. Analisis transkrip video YouTube berjudul "{judul}".
                Pilih 3 sampai 5 potongan terbaik (durasi ideal 30 sampai 60 detik per klip) yang:
                1. Paling berpotensi VIRAL (hook kuat, memancing rasa penasaran, emosional, atau kontroversial).
                2. Isinya paling DAGING & BERMANFAAT (tips inti, wawasan berharga, langkah praktis, atau cerita utama).

                Wajib balas HANYA dengan JSON array valid tanpa teks tambahan atau markdown:
                [
                  {{
                    "judul": "Judul menarik untuk klip ini",
                    "tipe": "VIRAL" atau "DAGING",
                    "start": "MM:SS",
                    "end": "MM:SS",
                    "alasan": "Alasan singkat 1-2 kalimat kenapa bagian ini menarik"
                  }}
                ]

                Transkrip:
                {transkrip[:30000]}
                """

                payload = {
                    'contents': [{'parts': [{'text': prompt}]}],
                    'generationConfig': {'temperature': 0.4},
                }

                resp_raw = self.safe_http_fetch(ydl, endpoint, payload)
                res_json = json.loads(resp_raw)

            if 'error' in res_json:
                err_msg = res_json['error'].get('message', 'API Error')[:85]
                Clock.schedule_once(lambda dt: self.finish_ui(f'API Error: {err_msg}', True, 0))
                return

            raw_text = res_json['candidates'][0]['content']['parts'][0]['text']
            clean_json = raw_text.replace('```json', '').replace('```', '').strip()
            clips = json.loads(clean_json)

            Clock.schedule_once(lambda dt: self.render_ai_cards(url, clips))
            Clock.schedule_once(
                lambda dt: self.finish_ui(
                    f'Selesai! {model_id} menemukan {len(clips)} klip. Belum ada video terunduh.',
                    False,
                    100,
                )
            )
        except Exception as e:
            err_clean = re.sub(r'\x1b\[[0-9;]*m', '', str(e))[:95]
            Clock.schedule_once(lambda dt: self.finish_ui(f'Gagal Analisis AI: {err_clean}', True, 0))

    def render_ai_cards(self, url, clips):
        self.ai_results_box.clear_widgets()
        for idx, clip in enumerate(clips, 1):
            tipe = str(clip.get('tipe', 'VIRAL')).upper()
            judul = clip.get('judul', f'Klip Rekomendasi #{idx}')
            start_t = clip.get('start', '00:00')
            end_t = clip.get('end', '00:45')
            alasan = clip.get('alasan', '')

            is_daging = 'DAGING' in tipe
            badge_color = '#34d399' if is_daging else '#fb7185'
            badge_text = 'ISI DAGING' if is_daging else 'VIRAL HOOK'
            dl_btn_color = (0.12, 0.68, 0.42, 1) if is_daging else (0.88, 0.16, 0.22, 1)

            card = ModernCard(bg_color=(0.11, 0.11, 0.15, 1))

            top_row = BoxLayout(orientation='horizontal', size_hint_y=None, height=dp(20))
            lbl_badge = Label(
                text=f'[b][color={badge_color}]{badge_text}[/color][/b]',
                markup=True,
                font_size='11sp',
                halign='left',
                valign='middle',
            )
            lbl_badge.bind(size=lbl_badge.setter('text_size'))

            lbl_time = Label(
                text=f'[b]{start_t} - {end_t}[/b]',
                markup=True,
                font_size='11sp',
                color=(0.82, 0.84, 0.90, 1),
                halign='right',
                valign='middle',
            )
            lbl_time.bind(size=lbl_time.setter('text_size'))
            top_row.add_widget(lbl_badge)
            top_row.add_widget(lbl_time)
            card.add_widget(top_row)

            lbl_title = Label(
                text=f'[b]{judul}[/b]',
                markup=True,
                font_size='14sp',
                color=(0.96, 0.96, 0.98, 1),
                size_hint_y=None,
                halign='left',
                valign='top',
            )
            lbl_title.bind(width=lambda inst, val: setattr(inst, 'text_size', (val, None)))
            lbl_title.bind(texture_size=lambda inst, val: setattr(inst, 'height', val[1] + dp(2)))
            card.add_widget(lbl_title)

            lbl_reason = Label(
                text=alasan,
                font_size='12sp',
                color=(0.64, 0.66, 0.72, 1),
                size_hint_y=None,
                halign='left',
                valign='top',
            )
            lbl_reason.bind(width=lambda inst, val: setattr(inst, 'text_size', (val, None)))
            lbl_reason.bind(texture_size=lambda inst, val: setattr(inst, 'height', val[1] + dp(4)))
            card.add_widget(lbl_reason)

            act_row = BoxLayout(orientation='horizontal', spacing=dp(8), size_hint_y=None, height=dp(40))
            btn_edit = RoundedButton(
                text='EDIT MANUAL',
                font_size='11sp',
                bold=True,
                btn_color=(0.20, 0.21, 0.27, 1),
                radius=10,
                size_hint_x=0.44,
            )
            btn_edit.bind(on_press=lambda inst, s=start_t, e=end_t: self.send_to_manual(s, e))

            btn_dl = RoundedButton(
                text=f'UNDUH KLIP #{idx}',
                font_size='11sp',
                bold=True,
                btn_color=dl_btn_color,
                radius=10,
                size_hint_x=0.56,
            )
            btn_dl.bind(
                on_press=lambda inst, u=url, s=start_t, e=end_t, i=idx, t=judul: self.start_ai_clip_download(u, s, e, i, t)
            )

            act_row.add_widget(btn_edit)
            act_row.add_widget(btn_dl)
            card.add_widget(act_row)

            self.ai_results_box.add_widget(card)

    def send_to_manual(self, start_t, end_t):
        self.start_input.text = start_t
        self.end_input.text = end_t
        self.switch_mode('manual')
        self.update_status(f'Waktu {start_t} - {end_t} dipindahkan ke Mode Manual.', False)


if __name__ == '__main__':
    YTClipperPro().run()