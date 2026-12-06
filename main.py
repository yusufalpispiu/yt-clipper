import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from kivy.app import App
from kivy.clock import Clock
from kivy.core.clipboard import Clipboard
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

if sys.stdout is None:
    sys.stdout = open(os.devnull, 'w')
if sys.stderr is None:
    sys.stderr = open(os.devnull, 'w')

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
        self.current_mode = 'manual'
        self.selected_format = '720p'
        self.is_busy = False
        self.format_buttons = {}

        data_dir = self.user_data_dir if hasattr(self, 'user_data_dir') else '.'
        os.makedirs(data_dir, exist_ok=True)
        self.store = JsonStore(os.path.join(data_dir, 'ytclipper_settings.json'))

        self.request_android_permissions()

        root = ScrollView(do_scroll_x=False)
        self.main_box = BoxLayout(
            orientation='vertical',
            padding=[dp(15), dp(18), dp(15), dp(28)],
            spacing=dp(13),
            size_hint_y=None
        )
        self.main_box.bind(minimum_height=self.main_box.setter('height'))

        # --- HEADER ---
        header = BoxLayout(orientation='vertical', size_hint_y=None, height=dp(56), spacing=dp(2))
        top_row = BoxLayout(orientation='horizontal', size_hint_y=None, height=dp(32))
        title_lbl = Label(
            text='[b][color=#ff3344]YT[/color] CLIPPER PRO [color=#9b5cff]+ AI[/color][/b]',
            markup=True,
            font_size='21sp',
            halign='left',
            valign='middle'
        )
        title_lbl.bind(size=title_lbl.setter('text_size'))

        self.model_badge = Label(
            text='GEMINI 2.5 FLASH',
            font_size='10sp',
            bold=True,
            color=(0.72, 0.54, 1.0, 1),
            size_hint_x=None,
            width=dp(135),
            halign='right',
            valign='middle'
        )
        self.model_badge.bind(size=self.model_badge.setter('text_size'))
        top_row.add_widget(title_lbl)
        top_row.add_widget(self.model_badge)

        sub_lbl = Label(
            text='Unduh & Potong Video YouTube Presisi Tinggi',
            font_size='12sp',
            color=(0.60, 0.62, 0.68, 1),
            size_hint_y=None,
            height=dp(20),
            halign='left',
            valign='middle'
        )
        sub_lbl.bind(size=sub_lbl.setter('text_size'))
        header.add_widget(top_row)
        header.add_widget(sub_lbl)
        self.main_box.add_widget(header)

        # --- CARD 1: TAUTAN VIDEO ---
        card_url = ModernCard()
        card_url.add_widget(self.make_lbl('[b]TAUTAN VIDEO[/b]', 11.5, (0.75, 0.77, 0.82, 1), 18, True))
        self.url_input = StyledInput(hint_text='https://youtu.be/...')
        card_url.add_widget(self.url_input)

        btn_row = BoxLayout(orientation='horizontal', spacing=dp(10), size_hint_y=None, height=dp(42))
        btn_paste = RoundedButton(text='TEMPEL LINK', font_size='12.5sp', bold=True, btn_color=(0.20, 0.22, 0.28, 1), radius=10)
        btn_paste.bind(on_press=self.paste_url)
        btn_clear = RoundedButton(text='HAPUS', font_size='12.5sp', bold=True, btn_color=(0.18, 0.18, 0.22, 1), radius=10, size_hint_x=0.45)
        btn_clear.bind(on_press=self.clear_inputs)
        btn_row.add_widget(btn_paste)
        btn_row.add_widget(btn_clear)
        card_url.add_widget(btn_row)
        self.main_box.add_widget(card_url)

        # --- MODE SWITCHER (2 TABS) ---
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
        self.ai_prefill_lbl = Label(text='', font_size='10.5sp', bold=True, color=(0.25, 0.92, 0.55, 1), halign='right')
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
        self.panel_manual.add_widget(self.make_lbl('Biarkan kosong jika ingin mengunduh video penuh.', 11, (0.52, 0.54, 0.60, 1), 18))

        # PANEL AI OTOMATIS
        self.panel_ai = ModernCard(bg_color=(0.12, 0.11, 0.16, 1))
        ai_top = BoxLayout(orientation='horizontal', size_hint_y=None, height=dp(20))
        ai_top.add_widget(self.make_lbl('[b]OTAK AI • VIRAL & DAGING[/b]', 11.5, (0.82, 0.72, 1.0, 1), 20, True))
        zero_dl_lbl = Label(text='Tanpa Unduh Video', font_size='10.5sp', bold=True, color=(0.25, 0.92, 0.55, 1), halign='right')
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
            text='ANALISIS MOMEN VIRAL & DAGING (AI)',
            font_size='12.5sp',
            bold=True,
            btn_color=(0.54, 0.22, 0.96, 1),
            radius=12,
            size_hint_y=None,
            height=dp(48)
        )
        self.btn_analyze_ai.bind(on_press=self.start_ai_analysis)
        self.panel_ai.add_widget(self.btn_analyze_ai)

        info_hint = Label(
            text='Mode Hemat Kuota: AI hanya membaca teks transkrip (~25 KB). Video belum diunduh sampai Anda klik Unduh Klip.',
            font_size='10.5sp',
            color=(0.60, 0.63, 0.70, 1),
            size_hint_y=None,
            height=dp(34),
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

        # --- CARD STATUS & PROGRESS ---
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
            valign='middle'
        )
        self.status_label.bind(size=self.status_label.setter('text_size'))
        card_status.add_widget(self.status_label)
        self.main_box.add_widget(card_status)

        self.update_badge()
        root.add_widget(self.main_box)
        return root

    def request_android_permissions(self):
        if platform == 'android':
            try:
                from android.permissions import Permission, request_permissions
                request_permissions([
                    Permission.INTERNET,
                    Permission.WRITE_EXTERNAL_STORAGE,
                    Permission.READ_EXTERNAL_STORAGE
                ])
            except Exception:
                pass

    def make_lbl(self, text, size, color, height, markup=False):
        lbl = Label(text=text, markup=markup, font_size=f'{size}sp', color=color, size_hint_y=None, height=dp(height), halign='left')
        lbl.bind(size=lbl.setter('text_size'))
        return lbl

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
            self.tab_ai_btn.set_color((0.54, 0.22, 0.96, 1))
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
            text='Tempel link video di atas, isi API Key, lalu tekan Analisis untuk menemukan titik hook viral & materi daging tanpa mengunduh video penuh.',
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
        self.start_input.text = ''
        self.end_input.text = ''
        self.ai_prefill_lbl.text = ''
        self.progress_bar.value = 0
        self.update_status('Kolom dibersihkan. Siap digunakan.', False)

    def select_format(self, key):
        self.selected_format = key
        for k, btn in self.format_buttons.items():
            btn.set_color((0.88, 0.16, 0.22, 1) if k == key else (0.17, 0.18, 0.23, 1))

    def sec_to_mmss(self, seconds):
        sec = max(0, int(float(seconds)))
        m, s = divmod(sec, 60)
        h, m = divmod(m, 60)
        if h > 0:
            return f'{h:02d}:{m:02d}:{s:02d}'
        return f'{m:02d}:{s:02d}'

    def time_to_sec(self, t_str):
        parts = [int(p) for p in t_str.strip().split(':')]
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

    def start_ai_analysis(self, instance):
        if self.is_busy:
            return
        url = self.url_input.text.strip()
        api_key = self.api_key_input.text.strip()
        provider = self.provider_spinner.text
        model_id = self.get_active_model()

        if not url:
            self.update_status('Masukkan tautan video YouTube dahulu!', True)
            return
        if not api_key:
            self.update_status(f'Masukkan API Key {provider} lalu klik Simpan Key!', True)
            return

        self.is_busy = True
        self.btn_analyze_ai.disabled = True
        self.btn_analyze_ai.set_color((0.35, 0.28, 0.48, 1))
        self.btn_analyze_ai.text = f'MEMINDAI TRANSKRIP ({model_id})...'
        self.progress_bar.value = 20
        self.update_status('Mengambil transkrip ringan (~25 KB, video tidak diunduh)...', False, is_live=True)

        threading.Thread(
            target=self.run_ai_pipeline,
            args=(url, api_key, provider, model_id),
            daemon=True
        ).start()

    def fetch_transcript_text(self, url):
        ydl_opts = {
            'skip_download': True,
            'ignore_no_formats_error': True,
            'check_formats': False,
            'writesubtitles': True,
            'writeautomaticsub': True,
            'subtitleslangs': ['id', 'en'],
            'extractor_args': {'youtube': {'player_client': ['android', 'web']}},
            'logger': LiveLogger(lambda m: None),
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            title = info.get('title', 'Video YouTube')
            duration = info.get('duration', 0)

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
                raise RuntimeError('Video ini tidak memiliki subtitle/transkrip otomatis.')

            json3_url = None
            for tr in chosen_tracks:
                if tr.get('ext') == 'json3':
                    json3_url = tr.get('url')
                    break
            if not json3_url:
                json3_url = chosen_tracks[0].get('url')

            raw_data = ydl.urlopen(json3_url).read().decode('utf-8', errors='ignore')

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

            transcript_joined = '\n'.join(lines)
            if len(transcript_joined) > 18000:
                transcript_joined = transcript_joined[:18000]
            return title, duration, transcript_joined

    def ydl_http_json(self, ydl_net, url, payload=None, headers=None):
        req_headers = headers or {}
        data_bytes = json.dumps(payload).encode('utf-8') if payload is not None else None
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
        ydl_net = yt_dlp.YoutubeDL({'quiet': True, 'no_warnings': True})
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
            'User-Agent': 'YTClipperPro/2.0'
        }
        code, res_json = self.ydl_http_json(ydl_net, endpoint, payload=payload, headers=headers)
        if code != 200 or 'choices' not in res_json:
            raise RuntimeError(res_json.get('_http_error', f'HTTP {code}'))
        return res_json['choices'][0]['message']['content'].strip(), model_id

    def run_ai_pipeline(self, url, api_key, provider, model_id):
        try:
            title, duration, transcript = self.fetch_transcript_text(url)
            Clock.schedule_once(lambda dt: self.set_progress(60, f'[{provider}] Menganalisis hook viral & isi daging...'))

            prompt = (
                f'Kamu adalah editor video profesional untuk YouTube Shorts, Reels, dan TikTok. '
                f'Berikut transkrip video berjudul "{title}" (durasi {self.sec_to_mmss(duration)}):\n\n'
                f'{transcript}\n\n'
                f'Temukan 4 potongan segmen terbaik (durasi masing-masing 30-75 detik) yang terdiri dari kategori '
                f'"VIRAL" (hook emosional/kontroversial/memancing rasa penasaran) dan "DAGING" (ilmu padat/langkah praktis). '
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

            Clock.schedule_once(lambda dt: self.finish_ai_ui(clips, f'{provider} • {used_model}'))
        except Exception as e:
            err_msg = str(e)[:105]
            Clock.schedule_once(lambda dt: self.fail_ai_ui(f'Gagal AI: {err_msg}'))

    def fail_ai_ui(self, msg):
        self.is_busy = False
        self.btn_analyze_ai.disabled = False
        self.btn_analyze_ai.set_color((0.54, 0.22, 0.96, 1))
        self.btn_analyze_ai.text = 'ANALISIS MOMEN VIRAL & DAGING (AI)'
        self.progress_bar.value = 0
        self.update_status(msg, True)

    def finish_ai_ui(self, clips, model_id):
        try:
            self.is_busy = False
            self.btn_analyze_ai.disabled = False
            self.btn_analyze_ai.set_color((0.54, 0.22, 0.96, 1))
            self.btn_analyze_ai.text = 'ANALISIS ULANG MOMEN VIRAL & DAGING (AI)'
            self.progress_bar.value = 100
            self.update_status(f'Selesai ({model_id})! Pilih klip di bawah untuk diunduh.', False, is_success=True)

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
                badge_lbl = Label(
                    text=f'[b]{"VIRAL HOOK" if is_viral else "ISI DAGING"}[/b]',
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

                btn_dl_clip = RoundedButton(
                    text=f'UNDUH KLIP #{idx}',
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
        if d['status'] == 'downloading':
            pct_str = re.sub(r'\x1b\[[0-9;]*m', '', d.get('_percent_str', '0%')).strip()
            speed_str = re.sub(r'\x1b\[[0-9;]*m', '', d.get('_speed_str', '')).strip()
            try:
                pct_val = float(pct_str.replace('%', ''))
            except Exception:
                pct_val = 25
            Clock.schedule_once(lambda dt: self.set_progress(pct_val, f'Mengunduh: {pct_str} ({speed_str})'))
        elif d['status'] == 'finished':
            Clock.schedule_once(lambda dt: self.set_progress(92, 'Menggabungkan & memotong media (FFmpeg)...'))

    def set_progress(self, val, text):
        self.progress_bar.value = val
        self.status_label.text = text
        self.status_label.color = (0.40, 0.75, 1.0, 1)

    def start_main_download(self, instance):
        start = self.start_input.text.strip()
        end = self.end_input.text.strip()
        self.trigger_download(start, end, '')

    def trigger_download(self, start, end, prefix):
        if self.is_busy:
            return
        url = self.url_input.text.strip()
        if not url:
            self.update_status('Masukkan tautan video YouTube dahulu!', True)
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

        self.is_busy = True
        self.dl_btn.disabled = True
        self.dl_btn.set_color((0.35, 0.35, 0.40, 1))
        self.dl_btn.text = 'SEDANG MEMPROSES...'
        self.progress_bar.value = 10
        self.update_status('Menghubungkan ke server YouTube...', False, is_live=True)

        threading.Thread(
            target=self.run_ytdlp,
            args=(url, start, end, s_sec, e_sec, is_cutting, self.selected_format, prefix),
            daemon=True
        ).start()

    def run_ytdlp(self, url, start, end, s_sec, e_sec, is_cutting, fmt, prefix):
        base_dir = '/storage/emulated/0/Download/YTClipper' if platform == 'android' else os.path.expanduser('~/Downloads/YTClipper')
        os.makedirs(base_dir, exist_ok=True)

        temp_tag = f'_tmp_{int(time.time())}_'
        res_tag = f'[{fmt.upper()}]'

        if fmt == 'm4a':
            fmt_str = 'bestaudio[ext=m4a]/bestaudio/best'
            fmt_sort = ['acodec:m4a', 'abr']
        else:
            target_res = '1080' if fmt == '1080p' else ('480' if fmt == '480p' else '720')
            fmt_str = 'bestvideo+bestaudio/best'
            fmt_sort = [f'res:{target_res}', 'vcodec:h264', 'acodec:m4a', 'ext:mp4:m4a']

        client_profiles = [
            ['visionos', 'ios_producer'],
            None,
            ['tv_embedded', 'mweb'],
            ['android', 'web']
        ]

        downloaded_file = None
        actual_res_label = 'Audio M4A' if fmt == 'm4a' else fmt.upper()
        last_error = None

        for idx, clients in enumerate(client_profiles):
            ydl_opts = {
                'outtmpl': os.path.join(base_dir, f'{temp_tag}%(title).50s.%(ext)s'),
                'noplaylist': True,
                'overwrites': True,
                'socket_timeout': 25,
                'retries': 2,
                'format': fmt_str,
                'format_sort': fmt_sort,
                'logger': LiveLogger(self.log_to_ui),
                'noprogress': False,
                'progress_hooks': [self.progress_hook],
            }
            if fmt != 'm4a':
                ydl_opts['merge_output_format'] = 'mp4'
            if clients is not None:
                ydl_opts['extractor_args'] = {'youtube': {'player_client': clients}}

            try:
                if idx > 0:
                    self.log_to_ui(f'Mencoba jalur alternatif YouTube (#{idx + 1})...')
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(url, download=True)
                    if fmt != 'm4a' and info:
                        w = info.get('width')
                        h = info.get('height')
                        if w and h:
                            actual_res_label = f'{w}x{h} MP4'
                    downloaded_file = ydl.prepare_filename(info)
                    if fmt != 'm4a' and not downloaded_file.endswith('.mp4') and os.path.exists(os.path.splitext(downloaded_file)[0] + '.mp4'):
                        downloaded_file = os.path.splitext(downloaded_file)[0] + '.mp4'
                last_error = None
                break
            except Exception as e:
                last_error = e
                for f in os.listdir(base_dir):
                    if f.startswith(temp_tag) or f.endswith('.part') or f.endswith('.ytdl'):
                        try:
                            os.remove(os.path.join(base_dir, f))
                        except Exception:
                            pass

        if last_error is not None:
            err_clean = re.sub(r'\x1b\[[0-9;]*m', '', str(last_error))[:105]
            Clock.schedule_once(lambda dt: self.finish_ui(f'Gagal: {err_clean}', True, 0))
            return

        try:
            if not downloaded_file or not os.path.exists(downloaded_file):
                candidates = [os.path.join(base_dir, f) for f in os.listdir(base_dir) if f.startswith(temp_tag)]
                if candidates:
                    downloaded_file = candidates[0]

            raw_name = os.path.basename(downloaded_file)
            if raw_name.startswith(temp_tag):
                raw_name = raw_name[len(temp_tag):]
            base_title = os.path.splitext(raw_name)[0]
            cut_suffix = f'_{start.replace(":", "")}-{end.replace(":", "")}' if is_cutting else ''

            if fmt == 'm4a':
                self.log_to_ui('Mengonversi ke audio murni M4A...')
                desired_name = f'{prefix}{base_title} {res_tag}{cut_suffix}.m4a'
                final_path = self.make_unique_path(base_dir, desired_name)

                trim_args = ['-ss', str(s_sec), '-to', str(e_sec)] if is_cutting else []
                is_already_m4a = downloaded_file.lower().endswith('.m4a')
                audio_codec_args = ['-c:a', 'copy'] if is_already_m4a else ['-c:a', 'aac', '-b:a', '192k']

                cmd = ['ffmpeg', '-y', *trim_args, '-i', downloaded_file, '-vn', *audio_codec_args, final_path]
                proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                if proc.returncode != 0 or not os.path.exists(final_path):
                    cmd_fallback = ['ffmpeg', '-y', *trim_args, '-i', downloaded_file, '-vn', '-c:a', 'aac', '-b:a', '192k', final_path]
                    proc = subprocess.run(cmd_fallback, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                    if proc.returncode != 0 or not os.path.exists(final_path):
                        raise RuntimeError('Gagal mengekstrak audio M4A pada perangkat.')

                if os.path.exists(downloaded_file):
                    try:
                        os.remove(downloaded_file)
                    except Exception:
                        pass

            elif is_cutting:
                self.log_to_ui(f'Memotong klip lokal {start} - {end}...')
                actual_ext = os.path.splitext(downloaded_file)[1] or '.mp4'
                desired_name = f'{prefix}{base_title} {res_tag}{cut_suffix}{actual_ext}'
                final_path = self.make_unique_path(base_dir, desired_name)

                cmd = [
                    'ffmpeg', '-y',
                    '-ss', str(s_sec),
                    '-to', str(e_sec),
                    '-i', downloaded_file,
                    '-c', 'copy',
                    '-avoid_negative_ts', 'make_zero',
                    final_path
                ]
                proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                if proc.returncode != 0 or not os.path.exists(final_path):
                    raise RuntimeError('Gagal memotong segmen media pada perangkat.')

                if os.path.exists(downloaded_file):
                    try:
                        os.remove(downloaded_file)
                    except Exception:
                        pass

            else:
                actual_ext = os.path.splitext(downloaded_file)[1] or '.mp4'
                desired_name = f'{prefix}{base_title} {res_tag}{actual_ext}'
                final_path = self.make_unique_path(base_dir, desired_name)
                shutil.move(downloaded_file, final_path)

            saved_name = os.path.basename(final_path)
            Clock.schedule_once(lambda dt: self.finish_ui(f'Selesai ({actual_res_label}): {saved_name[:38]}', False, 100))
        except Exception as e:
            err_clean = re.sub(r'\x1b\[[0-9;]*m', '', str(e))[:105]
            Clock.schedule_once(lambda dt: self.finish_ui(f'Gagal: {err_clean}', True, 0))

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
        self.dl_btn.text = 'MULAI UNDUH SEKARANG'
        self.progress_bar.value = prog_val
        self.update_status(msg, is_error, is_success=not is_error)


if __name__ == '__main__':
    YTClipperProAI().run()