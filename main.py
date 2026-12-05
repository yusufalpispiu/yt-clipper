import os
import threading
from kivy.app import App
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.spinner import Spinner
from kivy.uix.textinput import TextInput
from kivy.utils import platform
import yt_dlp

Window.clearcolor = (0.08, 0.08, 0.08, 1)


class YTClipperMobile(App):

  def build(self):
    if platform == 'android':
      from android.permissions import Permission, request_permissions

      request_permissions([
          Permission.INTERNET,
          Permission.WRITE_EXTERNAL_STORAGE,
          Permission.READ_EXTERNAL_STORAGE,
      ])

    layout = BoxLayout(orientation='vertical', padding=25, spacing=12)

    title = Label(
        text='YT Clipper Mobile',
        font_size='22sp',
        bold=True,
        color=(1, 0.23, 0.23, 1),
        size_hint_y=None,
        height=45,
    )
    layout.add_widget(title)

    # Input Link
    layout.add_widget(
        Label(text='Link Video YouTube:', size_hint_y=None, height=25, halign='left')
    )
    self.url_input = TextInput(
        hint_text='Tempel link YouTube di sini...',
        multiline=False,
        size_hint_y=None,
        height=45,
    )
    layout.add_widget(self.url_input)

    # Input Waktu (Mulai & Selesai)
    time_box = BoxLayout(
        orientation='horizontal', spacing=10, size_hint_y=None, height=70
    )

    start_box = BoxLayout(orientation='vertical')
    start_box.add_widget(Label(text='Mulai (00:44):', size_hint_y=None, height=25))
    self.start_input = TextInput(
        hint_text='00:00', multiline=False, size_hint_y=None, height=42
    )
    start_box.add_widget(self.start_input)

    end_box = BoxLayout(orientation='vertical')
    end_box.add_widget(Label(text='Selesai (01:30):', size_hint_y=None, height=25))
    self.end_input = TextInput(
        hint_text='01:00', multiline=False, size_hint_y=None, height=42
    )
    end_box.add_widget(self.end_input)

    time_box.add_widget(start_box)
    time_box.add_widget(end_box)
    layout.add_widget(time_box)

    layout.add_widget(
        Label(
            text='*Kosongkan waktu jika ingin download penuh',
            font_size='12sp',
            color=(0.6, 0.6, 0.6, 1),
            size_hint_y=None,
            height=20,
        )
    )

    # Pilihan Format & Resolusi
    layout.add_widget(
        Label(text='Format / Resolusi:', size_hint_y=None, height=25)
    )
    self.format_spinner = Spinner(
        text='Video MP4 - 720p (HD)',
        values=(
            'Video MP4 - Terbaik (1080p/4K)',
            'Video MP4 - 1080p (Full HD)',
            'Video MP4 - 720p (HD)',
            'Video MP4 - 480p (Hemat)',
            'Audio MP3 (Suara Saja)',
        ),
        size_hint_y=None,
        height=48,
    )
    layout.add_widget(self.format_spinner)

    # Tombol Download
    self.dl_btn = Button(
        text='DOWNLOAD SEKARANG',
        background_color=(0.85, 0.14, 0.14, 1),
        bold=True,
        size_hint_y=None,
        height=55,
    )
    self.dl_btn.bind(on_press=self.start_download)
    layout.add_widget(self.dl_btn)

    # Status Label
    self.status_label = Label(
        text='Siap digunakan. File tersimpan di folder Download HP.',
        font_size='13sp',
        color=(0.8, 0.8, 0.8, 1),
        halign='center',
    )
    layout.add_widget(self.status_label)

    return layout

  def time_to_sec(self, t_str):
    parts = [int(p) for p in t_str.strip().split(':')]
    if len(parts) == 2:
      return parts[0] * 60 + parts[1]
    elif len(parts) == 3:
      return parts[0] * 3600 + parts[1] * 60 + parts[2]
    return int(parts[0])

  def start_download(self, instance):
    url = self.url_input.text.strip()
    start = self.start_input.text.strip()
    end = self.end_input.text.strip()
    pilihan = self.format_spinner.text

    if not url:
      self.status_label.text = 'Masukkan link YouTube terlebih dahulu!'
      return

    if (start and not end) or (not start and end):
      self.status_label.text = 'Isi kedua kolom waktu, atau kosongkan keduanya.'
      return

    self.dl_btn.disabled = True
    self.dl_btn.text = 'SEDANG MEMPROSES...'
    self.status_label.text = 'Mengunduh & memproses... Jangan tutup aplikasi.'

    threading.Thread(
        target=self.run_ytdlp, args=(url, start, end, pilihan), daemon=True
    ).start()

  def run_ytdlp(self, url, start, end, pilihan):
    save_dir = (
        '/storage/emulated/0/Download'
        if platform == 'android'
        else os.path.expanduser('~/Downloads')
    )
    os.makedirs(save_dir, exist_ok=True)

    ydl_opts = {
        'outtmpl': os.path.join(save_dir, '%(title)s.%(ext)s'),
        'noplaylist': True,
    }

    if 'Audio MP3' in pilihan:
      ydl_opts['format'] = 'bestaudio/best'
      ydl_opts['postprocessors'] = [{
          'key': 'FFmpegExtractAudio',
          'preferredcodec': 'mp3',
          'preferredquality': '192',
      }]
    elif '1080p' in pilihan and 'Terbaik' not in pilihan:
      ydl_opts['format'] = 'bestvideo[height<=1080]+bestaudio/best[height<=1080]'
      ydl_opts['merge_output_format'] = 'mp4'
    elif '720p' in pilihan:
      ydl_opts['format'] = 'bestvideo[height<=720]+bestaudio/best[height<=720]'
      ydl_opts['merge_output_format'] = 'mp4'
    elif '480p' in pilihan:
      ydl_opts['format'] = 'bestvideo[height<=480]+bestaudio/best[height<=480]'
      ydl_opts['merge_output_format'] = 'mp4'
    else:
      ydl_opts['format'] = 'bestvideo+bestaudio/best'
      ydl_opts['merge_output_format'] = 'mp4'

    if start and end:
      try:
        s_sec = self.time_to_sec(start)
        e_sec = self.time_to_sec(end)
        ydl_opts['download_ranges'] = lambda info_dict, ydl: [{
            'start_time': s_sec,
            'end_time': e_sec,
        }]
        ydl_opts['force_keyframes_at_cuts'] = True
      except Exception:
        Clock.schedule_once(
            lambda dt: self.finish_ui(
                'Format waktu salah! Gunakan format MM:SS (contoh 01:30).', True
            )
        )
        return

    try:
      with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        ydl.download([url])
      Clock.schedule_once(
          lambda dt: self.finish_ui(
              'Selesai! Cek hasil unduhan di folder Download HP.', False
          )
      )
    except Exception as e:
      err = str(e)[:120]
      Clock.schedule_once(
          lambda dt: self.finish_ui(f'Gagal: {err}', True)
      )

  def finish_ui(self, msg, is_error):
    self.dl_btn.disabled = False
    self.dl_btn.text = 'DOWNLOAD SEKARANG'
    self.status_label.text = msg
    self.status_label.color = (1, 0.3, 0.3, 1) if is_error else (0.3, 1, 0.4, 1)


if __name__ == '__main__':
  YTClipperMobile().run()
