import os
import re
import sys
import threading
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
from kivy.uix.textinput import TextInput
from kivy.utils import platform
import yt_dlp

if sys.stdout is None:
  sys.stdout = open(os.devnull, 'w')
if sys.stderr is None:
  sys.stderr = open(os.devnull, 'w')

Window.clearcolor = (0.06, 0.06, 0.08, 1)


class LiveLogger:

  def __init__(self, status_callback):
    self.status_callback = status_callback

  def debug(self, msg):
    if '[download]' in msg or '[Merger]' in msg or 'ffmpeg' in msg.lower():
      clean = re.sub(r'\x1b\[[0-9;]*m', '', msg).strip()
      if clean:
        self.status_callback(clean[:65])

  def info(self, msg):
    clean = re.sub(r'\x1b\[[0-9;]*m', '', msg).strip()
    if clean:
      self.status_callback(clean[:65])

  def warning(self, msg):
    pass

  def error(self, msg):
    clean = re.sub(r'\x1b\[[0-9;]*m', '', msg).strip()
    if clean:
      self.status_callback(f'Error: {clean[:65]}')


class ModernCard(BoxLayout):

  def __init__(self, bg_color=(0.11, 0.11, 0.14, 1), **kwargs):
    super().__init__(**kwargs)
    self.orientation = 'vertical'
    self.padding = [dp(16), dp(14), dp(16), dp(14)]
    self.spacing = dp(10)
    self.size_hint_y = None
    self.bind(minimum_height=self.setter('height'))

    with self.canvas.before:
      Color(*bg_color)
      self.rect = RoundedRectangle(
          pos=self.pos, size=self.size, radius=[dp(14)]
      )
      Color(0.22, 0.22, 0.28, 0.7)
      self.border = Line(
          rounded_rectangle=(self.x, self.y, self.width, self.height, dp(14)),
          width=1.1,
      )

    self.bind(pos=self.update_graphics, size=self.update_graphics)

  def update_graphics(self, *args):
    self.rect.pos = self.pos
    self.rect.size = self.size
    self.border.rounded_rectangle = (
        self.x,
        self.y,
        self.width,
        self.height,
        dp(14),
    )


class RoundedButton(Button):

  def __init__(self, btn_color=(0.88, 0.16, 0.22, 1), radius=12, **kwargs):
    super().__init__(**kwargs)
    self.background_normal = ''
    self.background_down = ''
    self.background_color = (0, 0, 0, 0)
    self.btn_color = btn_color
    self.radius = dp(radius)

    with self.canvas.before:
      self.color_inst = Color(*self.btn_color)
      self.rect = RoundedRectangle(
          pos=self.pos, size=self.size, radius=[self.radius]
      )

    self.bind(pos=self.update_rect, size=self.update_rect)

  def set_color(self, new_color):
    self.btn_color = new_color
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
    self.font_size = '15sp'
    self.multiline = False
    self.size_hint_y = None
    self.height = dp(52)
    self.padding = [dp(14), dp(15), dp(14), dp(10)]


class YTClipperPro(App):

  def build(self):
    self.selected_format = '720p'
    self.format_buttons = {}
    self.request_android_permissions()

    root = ScrollView(do_scroll_x=False)
    main_box = BoxLayout(
        orientation='vertical',
        padding=[dp(16), dp(20), dp(16), dp(28)],
        spacing=dp(14),
        size_hint_y=None,
    )
    main_box.bind(minimum_height=main_box.setter('height'))

    # --- HEADER ---
    header = BoxLayout(
        orientation='vertical', size_hint_y=None, height=dp(58), spacing=dp(2)
    )
    title_lbl = Label(
        text='[b][color=#ff3344]YT[/color] CLIPPER PRO[/b]',
        markup=True,
        font_size='23sp',
        halign='left',
        valign='middle',
    )
    title_lbl.bind(size=title_lbl.setter('text_size'))

    sub_lbl = Label(
        text='Unduh & Potong Video YouTube Presisi Tinggi',
        font_size='12sp',
        color=(0.60, 0.62, 0.68, 1),
        halign='left',
        valign='middle',
    )
    sub_lbl.bind(size=sub_lbl.setter('text_size'))
    header.add_widget(title_lbl)
    header.add_widget(sub_lbl)
    main_box.add_widget(header)

    # --- KARTU 1: LINK YOUTUBE ---
    card_url = ModernCard()
    lbl_url = Label(
        text='[b]TAUTAN VIDEO[/b]',
        markup=True,
        font_size='12sp',
        color=(0.75, 0.77, 0.82, 1),
        size_hint_y=None,
        height=dp(20),
        halign='left',
    )
    lbl_url.bind(size=lbl_url.setter('text_size'))
    card_url.add_widget(lbl_url)

    self.url_input = StyledInput(hint_text='https://youtu.be/...')
    card_url.add_widget(self.url_input)

    btn_row = BoxLayout(
        orientation='horizontal', spacing=dp(10), size_hint_y=None, height=dp(42)
    )
    btn_paste = RoundedButton(
        text='TEMPEL LINK',
        font_size='13sp',
        bold=True,
        btn_color=(0.20, 0.22, 0.28, 1),
        radius=10,
    )
    btn_paste.bind(on_press=self.paste_url)

    btn_clear = RoundedButton(
        text='HAPUS',
        font_size='13sp',
        bold=True,
        btn_color=(0.18, 0.18, 0.22, 1),
        radius=10,
        size_hint_x=0.45,
    )
    btn_clear.bind(on_press=self.clear_inputs)

    btn_row.add_widget(btn_paste)
    btn_row.add_widget(btn_clear)
    card_url.add_widget(btn_row)
    main_box.add_widget(card_url)

    # --- KARTU 2: PEMOTONG DURASI ---
    card_time = ModernCard()
    lbl_time = Label(
        text='[b]POTONG DURASI (OPSIONAL)[/b]',
        markup=True,
        font_size='12sp',
        color=(0.75, 0.77, 0.82, 1),
        size_hint_y=None,
        height=dp(20),
        halign='left',
    )
    lbl_time.bind(size=lbl_time.setter('text_size'))
    card_time.add_widget(lbl_time)

    time_grid = GridLayout(
        cols=2, spacing=dp(12), size_hint_y=None, height=dp(76)
    )
    start_col = BoxLayout(orientation='vertical', spacing=dp(4))
    lbl_s = Label(
        text='Mulai (MM:SS)',
        font_size='12sp',
        color=(0.6, 0.62, 0.68, 1),
        size_hint_y=None,
        height=dp(18),
        halign='left',
    )
    lbl_s.bind(size=lbl_s.setter('text_size'))
    self.start_input = StyledInput(hint_text='00:00')
    start_col.add_widget(lbl_s)
    start_col.add_widget(self.start_input)

    end_col = BoxLayout(orientation='vertical', spacing=dp(4))
    lbl_e = Label(
        text='Selesai (MM:SS)',
        font_size='12sp',
        color=(0.6, 0.62, 0.68, 1),
        size_hint_y=None,
        height=dp(18),
        halign='left',
    )
    lbl_e.bind(size=lbl_e.setter('text_size'))
    self.end_input = StyledInput(hint_text='01:30')
    end_col.add_widget(lbl_e)
    end_col.add_widget(self.end_input)

    time_grid.add_widget(start_col)
    time_grid.add_widget(end_col)
    card_time.add_widget(time_grid)

    hint_time = Label(
        text='Biarkan kosong jika ingin mengunduh video penuh.',
        font_size='11sp',
        color=(0.52, 0.54, 0.60, 1),
        size_hint_y=None,
        height=dp(18),
        halign='left',
    )
    hint_time.bind(size=hint_time.setter('text_size'))
    card_time.add_widget(hint_time)
    main_box.add_widget(card_time)

    # --- KARTU 3: PILIHAN KUALITAS ---
    card_fmt = ModernCard()
    lbl_fmt = Label(
        text='[b]FORMAT & RESOLUSI[/b]',
        markup=True,
        font_size='12sp',
        color=(0.75, 0.77, 0.82, 1),
        size_hint_y=None,
        height=dp(20),
        halign='left',
    )
    lbl_fmt.bind(size=lbl_fmt.setter('text_size'))
    card_fmt.add_widget(lbl_fmt)

    fmt_grid = GridLayout(
        cols=2, spacing=dp(10), size_hint_y=None, height=dp(96)
    )
    options = [
        ('1080p', 'MP4 • 1080p FHD'),
        ('720p', 'MP4 • 720p HD'),
        ('480p', 'MP4 • 480p Hemat'),
        ('mp3', 'MP3 • Audio 192k'),
    ]
    for key, label_txt in options:
      is_active = key == self.selected_format
      btn = RoundedButton(
          text=label_txt,
          font_size='13sp',
          bold=True,
          btn_color=(0.88, 0.16, 0.22, 1)
          if is_active
          else (0.17, 0.18, 0.23, 1),
          radius=11,
      )
      btn.bind(on_press=lambda inst, k=key: self.select_format(k))
      self.format_buttons[key] = btn
      fmt_grid.add_widget(btn)

    card_fmt.add_widget(fmt_grid)
    main_box.add_widget(card_fmt)

    # --- TOMBOL UTAMA ---
    self.dl_btn = RoundedButton(
        text='MULAI UNDUH SEKARANG',
        font_size='15sp',
        bold=True,
        btn_color=(0.90, 0.15, 0.22, 1),
        radius=14,
        size_hint_y=None,
        height=dp(54),
    )
    self.dl_btn.bind(on_press=self.start_download)
    main_box.add_widget(self.dl_btn)

    # --- KARTU 4: STATUS & PROGRESS ---
    card_status = ModernCard(bg_color=(0.09, 0.09, 0.12, 1))
    self.progress_bar = ProgressBar(
        max=100, value=0, size_hint_y=None, height=dp(10)
    )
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

  def request_android_permissions(self):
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

  def paste_url(self, instance):
    try:
      clip = Clipboard.paste()
      if clip:
        self.url_input.text = clip.strip()
        self.update_status('Tautan berhasil ditempel dari clipboard.', False)
    except Exception:
      self.update_status('Gagal membaca clipboard.', True)

  def clear_inputs(self, instance):
    self.url_input.text = ''
    self.start_input.text = ''
    self.end_input.text = ''
    self.progress_bar.value = 0
    self.update_status('Kolom dibersihkan. Siap digunakan.', False)

  def select_format(self, key):
    self.selected_format = key
    for k, btn in self.format_buttons.items():
      if k == key:
        btn.set_color((0.88, 0.16, 0.22, 1))
      else:
        btn.set_color((0.17, 0.18, 0.23, 1))

  def time_to_sec(self, t_str):
    parts = [int(p) for p in t_str.strip().split(':')]
    if len(parts) == 2:
      return parts[0] * 60 + parts[1]
    elif len(parts) == 3:
      return parts[0] * 3600 + parts[1] * 60 + parts[2]
    return int(parts[0])

  def log_to_ui(self, msg):
    Clock.schedule_once(lambda dt: self.set_live_text(msg))

  def set_live_text(self, text):
    if self.dl_btn.disabled:
      self.status_label.text = text
      self.status_label.color = (0.40, 0.75, 1.0, 1)

  def progress_hook(self, d):
    if d['status'] == 'downloading':
      pct_str = re.sub(
          r'\x1b\[[0-9;]*m', '', d.get('_percent_str', '0%')
      ).strip()
      speed_str = re.sub(
          r'\x1b\[[0-9;]*m', '', d.get('_speed_str', '')
      ).strip()
      try:
        pct_val = float(pct_str.replace('%', ''))
      except Exception:
        pct_val = 25
      Clock.schedule_once(
          lambda dt: self.set_progress(
              pct_val, f'Mengunduh: {pct_str} ({speed_str})'
          )
      )
    elif d['status'] == 'finished':
      Clock.schedule_once(
          lambda dt: self.set_progress(
              92, 'Menggabungkan & memotong video (FFmpeg)...'
          )
      )

  def set_progress(self, val, text):
    self.progress_bar.value = val
    self.status_label.text = text
    self.status_label.color = (0.40, 0.75, 1.0, 1)

  def start_download(self, instance):
    url = self.url_input.text.strip()
    start = self.start_input.text.strip()
    end = self.end_input.text.strip()

    if not url:
      self.update_status('Masukkan tautan video YouTube terlebih dahulu!', True)
      return

    if (start and not end) or (not start and end):
      self.update_status(
          'Isi kedua waktu (Mulai & Selesai), atau kosongkan keduanya.', True
      )
      return

    self.dl_btn.disabled = True
    self.dl_btn.set_color((0.35, 0.35, 0.40, 1))
    self.dl_btn.text = 'SEDANG MEMPROSES...'
    self.progress_bar.value = 10
    self.update_status('Mengambil info video dari YouTube...', False)

    threading.Thread(
        target=self.run_ytdlp,
        args=(url, start, end, self.selected_format),
        daemon=True,
    ).start()

  def run_ytdlp(self, url, start, end, fmt):
    base_dir = (
        '/storage/emulated/0/Download/YTClipper'
        if platform == 'android'
        else os.path.expanduser('~/Downloads/YTClipper')
    )
    os.makedirs(base_dir, exist_ok=True)

    ydl_opts = {
        'outtmpl': os.path.join(base_dir, '%(title)s.%(ext)s'),
        'noplaylist': True,
        'socket_timeout': 20,
        'retries': 3,
        'extractor_args': {'youtube': {'player_client': ['android', 'web']}},
        'logger': LiveLogger(self.log_to_ui),
        'noprogress': False,
        'progress_hooks': [self.progress_hook],
    }

    if fmt == 'mp3':
      ydl_opts['format'] = 'bestaudio/best'
      ydl_opts['postprocessors'] = [{
          'key': 'FFmpegExtractAudio',
          'preferredcodec': 'mp3',
          'preferredquality': '192',
      }]
    elif fmt == '1080p':
      ydl_opts['format'] = (
          'bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/best[height<=1080][ext=mp4]/best[height<=1080]'
      )
      ydl_opts['merge_output_format'] = 'mp4'
    elif fmt == '480p':
      ydl_opts['format'] = (
          'bestvideo[height<=480][ext=mp4]+bestaudio[ext=m4a]/best[height<=480][ext=mp4]/best[height<=480]'
      )
      ydl_opts['merge_output_format'] = 'mp4'
    else:
      ydl_opts['format'] = (
          'bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720][ext=mp4]/best[height<=720]'
      )
      ydl_opts['merge_output_format'] = 'mp4'

    if start and end:
      try:
        s_sec = self.time_to_sec(start)
        e_sec = self.time_to_sec(end)
        if e_sec <= s_sec:
          Clock.schedule_once(
              lambda dt: self.finish_ui(
                  'Waktu Selesai harus lebih besar dari Waktu Mulai!', True
              )
          )
          return
        self.log_to_ui(f'Memotong segmen {start} - {end} via FFmpeg...')
        ydl_opts['download_ranges'] = lambda info_dict, ydl: [{
            'start_time': s_sec,
            'end_time': e_sec,
        }]
        ydl_opts['force_keyframes_at_cuts'] = True
      except Exception:
        Clock.schedule_once(
            lambda dt: self.finish_ui(
                'Format waktu salah! Gunakan MM:SS (contoh 01:25).', True
            )
        )
        return

    try:
      with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        ydl.download([url])
      Clock.schedule_once(
          lambda dt: self.finish_ui(
              'Selesai! Cek file di folder Download/YTClipper.', False, 100
          )
      )
    except Exception as e:
      err_clean = re.sub(r'\x1b\[[0-9;]*m', '', str(e))[:110]
      Clock.schedule_once(
          lambda dt: self.finish_ui(f'Gagal: {err_clean}', True, 0)
      )

  def update_status(self, msg, is_error):
    self.status_label.text = msg
    self.status_label.color = (
        (1.0, 0.35, 0.38, 1) if is_error else (0.75, 0.78, 0.85, 1)
    )

  def finish_ui(self, msg, is_error, prog_val=0):
    self.dl_btn.disabled = False
    self.dl_btn.set_color((0.90, 0.15, 0.22, 1))
    self.dl_btn.text = 'MULAI UNDUH SEKARANG'
    self.progress_bar.value = prog_val
    self.status_label.text = msg
    self.status_label.color = (
        (1.0, 0.35, 0.38, 1) if is_error else (0.25, 0.92, 0.48, 1)
    )


if __name__ == '__main__':
  YTClipperPro().run()
