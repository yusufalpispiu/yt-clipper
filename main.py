import json
import os
import random
import re
import shutil
import socket
import ssl
import struct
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

_orig_getaddrinfo = socket.getaddrinfo
_dns_cache = {}
_dns_lock = threading.Lock()


def _bind_android_internet_network():
    """Hanya mengikat jaringan jika active network kosong, dan wajib tidak dibatasi operator (NOT_RESTRICTED)."""
    try:
        from jnius import autoclass
        PythonActivity = autoclass('org.kivy.android.PythonActivity')
        Context = autoclass('android.content.Context')
        activity = PythonActivity.mActivity
        if activity is None:
            return False
        cm = activity.getSystemService(Context.CONNECTIVITY_SERVICE)
        if cm is None:
            return False

        # Jika sistem Android sudah punya jaringan aktif default, jangan ditimpa
        if cm.getActiveNetwork() is not None:
            return True

        chosen_net = None
        all_nets = cm.getAllNetworks()
        for net in all_nets:
            caps = cm.getNetworkCapabilities(net)
            if caps is None:
                continue
            has_internet = caps.hasCapability(12)       # NET_CAPABILITY_INTERNET
            not_restricted = caps.hasCapability(13)     # NET_CAPABILITY_NOT_RESTRICTED (hindari jalur IMS/VoLTE)
            is_validated = caps.hasCapability(16)       # NET_CAPABILITY_VALIDATED
            if has_internet and not_restricted and is_validated:
                chosen_net = net
                break

        if chosen_net is not None:
            cm.bindProcessToNetwork(chosen_net)
            return True
    except Exception:
        pass
    return False


def _java_dns_resolve(host):
    """Resolusi DNS menggunakan stack jaringan Java/JVM Android (sama seperti Chrome/YouTube)."""
    ips = []
    try:
        from jnius import autoclass
        InetAddress = autoclass('java.net.InetAddress')
        addrs = InetAddress.getAllByName(host)
        for addr in addrs:
            ip_str = addr.getHostAddress()
            if not ip_str:
                continue
            if '%' in ip_str:
                ip_str = ip_str.split('%')[0]
            fam = socket.AF_INET6 if ':' in ip_str else socket.AF_INET
            item = (fam, ip_str)
            if item not in ips:
                ips.append(item)
    except Exception:
        pass
    return ips


def _query_doh_tcp443(host, qtype_str, doh_ip, sni_host, path_prefix):
    """Resolusi DNS-over-HTTPS melalui TCP Port 443 (anti-blokir port 53 operator seluler)."""
    ips = []
    fam_conn = socket.AF_INET6 if ':' in doh_ip else socket.AF_INET
    addr_conn = (doh_ip, 443, 0, 0) if fam_conn == socket.AF_INET6 else (doh_ip, 443)
    raw_sock = socket.socket(fam_conn, socket.SOCK_STREAM)
    raw_sock.settimeout(4.0)
    tls_sock = None
    try:
        raw_sock.connect(addr_conn)
        ctx = ssl._create_unverified_context()
        tls_sock = ctx.wrap_socket(raw_sock, server_hostname=sni_host)
        req_str = (
            f'GET {path_prefix}?name={host}&type={qtype_str} HTTP/1.1\r\n'
            f'Host: {sni_host}\r\n'
            'Accept: application/dns-json\r\n'
            'Connection: close\r\n\r\n'
        )
        tls_sock.sendall(req_str.encode('ascii'))
        chunks = []
        while True:
            data = tls_sock.recv(4096)
            if not data:
                break
            chunks.append(data)
        raw_resp = b''.join(chunks).decode('utf-8', errors='ignore')
        body = raw_resp.split('\r\n\r\n', 1)[1] if '\r\n\r\n' in raw_resp else raw_resp
        json_start = body.find('{')
        json_end = body.rfind('}')
        if json_start != -1 and json_end != -1:
            parsed = json.loads(body[json_start:json_end + 1])
            for ans in parsed.get('Answer', []):
                ans_type = ans.get('type')
                ans_data = str(ans.get('data', '')).strip()
                if ans_type == 1 and '.' in ans_data:
                    item = (socket.AF_INET, ans_data)
                    if item not in ips:
                        ips.append(item)
                elif ans_type == 28 and ':' in ans_data:
                    item = (socket.AF_INET6, ans_data)
                    if item not in ips:
                        ips.append(item)
    except Exception:
        pass
    finally:
        try:
            if tls_sock is not None:
                tls_sock.close()
            else:
                raw_sock.close()
        except Exception:
            pass
    return ips


def _doh_dns_resolve(host):
    doh_endpoints = [
        ('1.1.1.1', 'cloudflare-dns.com', '/dns-query'),
        ('8.8.8.8', 'dns.google', '/resolve'),
        ('2606:4700:4700::1111', 'cloudflare-dns.com', '/dns-query'),
        ('2001:4860:4860::8888', 'dns.google', '/resolve'),
    ]
    ips = []
    for doh_ip, sni_host, path_prefix in doh_endpoints:
        for qtype_str in ('A', 'AAAA'):
            found = _query_doh_tcp443(host, qtype_str, doh_ip, sni_host, path_prefix)
            for item in found:
                if item not in ips:
                    ips.append(item)
        if ips:
            break
    return ips


def _parse_dns_name(buf, offset):
    labels = []
    jumped = False
    orig_offset = offset
    steps = 0
    while offset < len(buf) and steps < 64:
        steps += 1
        length = buf[offset]
        if length == 0:
            if not jumped:
                orig_offset = offset + 1
            break
        if (length & 0xC0) == 0xC0:
            if offset + 1 >= len(buf):
                break
            ptr = ((length & 0x3F) << 8) | buf[offset + 1]
            if not jumped:
                orig_offset = offset + 2
            offset = ptr
            jumped = True
        else:
            offset += 1
            labels.append(buf[offset:offset + length].decode('ascii', errors='ignore'))
            offset += length
            if not jumped:
                orig_offset = offset
    return '.'.join(labels), orig_offset


def _query_udp_dns_server(host, qtype, dns_ip):
    txid = random.randint(0, 65535)
    header = struct.pack('!HHHHHH', txid, 0x0100, 1, 0, 0, 0)
    qname = b''.join(bytes([len(p)]) + p.encode('ascii') for p in host.strip('.').split('.')) + b'\x00'
    question = struct.pack('!HH', qtype, 1)
    packet = header + qname + question

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(3.0)
    try:
        sock.sendto(packet, (dns_ip, 53))
        resp, _ = sock.recvfrom(2048)
    finally:
        sock.close()

    if len(resp) < 12:
        return []
    r_txid, _, qdcount, ancount, _, _ = struct.unpack('!HHHHHH', resp[:12])
    if r_txid != txid or ancount == 0:
        return []

    pos = 12
    for _ in range(qdcount):
        _, pos = _parse_dns_name(resp, pos)
        pos += 4

    ips = []
    for _ in range(ancount):
        if pos >= len(resp):
            break
        _, pos = _parse_dns_name(resp, pos)
        if pos + 10 > len(resp):
            break
        rtype, _, _, rdlength = struct.unpack('!HHIH', resp[pos:pos + 10])
        pos += 10
        rdata = resp[pos:pos + rdlength]
        pos += rdlength
        if rtype == 1 and rdlength == 4:
            ips.append((socket.AF_INET, socket.inet_ntop(socket.AF_INET, rdata)))
        elif rtype == 28 and rdlength == 16:
            ips.append((socket.AF_INET6, socket.inet_ntop(socket.AF_INET6, rdata)))
    return ips


def _udp_dns_resolve(host):
    ips = []
    for dns_ip in ('8.8.8.8', '1.1.1.1'):
        for qt in (1, 28):
            try:
                found = _query_udp_dns_server(host, qt, dns_ip)
                for item in found:
                    if item not in ips:
                        ips.append(item)
            except Exception:
                pass
        if ips:
            break
    return ips


def _build_addrinfo_tuples(resolved_ips, port, family=0, type=0, proto=0):
    port_num = int(port) if port is not None else 0
    socktypes = [type] if type else [socket.SOCK_STREAM, socket.SOCK_DGRAM]
    results = []
    for fam, ip in resolved_ips:
        if family not in (0, socket.AF_UNSPEC) and fam != family:
            continue
        for st in socktypes:
            pr = proto if proto else (socket.IPPROTO_TCP if st == socket.SOCK_STREAM else socket.IPPROTO_UDP)
            sa = (ip, port_num) if fam == socket.AF_INET else (ip, port_num, 0, 0)
            results.append((fam, st, pr, '', sa))
    return results


def _smart_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    try:
        return _orig_getaddrinfo(host, port, family, type, proto, flags)
    except socket.gaierror:
        if host and not isinstance(host, bytes):
            now = time.time()
            with _dns_lock:
                cached = _dns_cache.get(host)
                if cached and (now - cached[0]) < 300:
                    tuples = _build_addrinfo_tuples(cached[1], port, family, type, proto)
                    if tuples:
                        return tuples

            _bind_android_internet_network()
            try:
                return _orig_getaddrinfo(host, port, family, type, proto, flags)
            except socket.gaierror:
                pass

            resolved = _java_dns_resolve(host)
            if not resolved:
                resolved = _doh_dns_resolve(host)
            if not resolved:
                resolved = _udp_dns_resolve(host)

            if resolved:
                with _dns_lock:
                    _dns_cache[host] = (now, resolved)
                tuples = _build_addrinfo_tuples(resolved, port, family, type, proto)
                if tuples:
                    return tuples
        raise


socket.getaddrinfo = _smart_getaddrinfo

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
from kivy.uix.filechooser import FileChooserIconView
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.modalview import ModalView
from kivy.uix.progressbar import ProgressBar
from kivy.uix.scrollview import ScrollView
from kivy.uix.spinner import Spinner
from kivy.uix.textinput import TextInput
from kivy.utils import platform
import yt_dlp
from yt_dlp.networking import Request as YdlRequest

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
        self.selected_ratio = 'asli'
        self.selected_sub_style = 'none'
        self.selected_wm_mode = 'none'
        self.selected_wm_pos = 'top_right'
        self.wm_logo_path = ''
        self._ffmpeg_ass_supported = None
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
        self.ai_prefill_lbl = Label(text='', font_size='10.5sp', bold=True, color=(0.25, 0.92, 0.55, 1), size_hint_x=None, width=dp(95), halign='right')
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
        zero_dl_lbl = Label(text='Tanpa Unduh Video', font_size='10.5sp', bold=True, color=(0.25, 0.92, 0.55, 1), size_hint_x=None, width=dp(115), halign='right')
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

        # --- CARD: ASPEK RASIO VIDEO ---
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
        self.main_box.add_widget(card_ratio)

        # --- CARD: SUBTITLE OTOMATIS ---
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
        self.main_box.add_widget(card_sub)

        # --- CARD: WATERMARK CUSTOM (TULISAN / LOGO) ---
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
        logo_init_txt = f'Logo: {os.path.basename(self.wm_logo_path)}' if self.wm_logo_path else 'Belum ada file logo dipilih'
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
                btn_color=(0.54, 0.22, 0.96, 1) if p_key == self.selected_wm_pos else (0.16, 0.16, 0.22, 1),
                radius=9
            )
            p_btn.bind(on_press=lambda inst, k=p_key: self.select_wm_pos(k))
            self.wm_pos_buttons[p_key] = p_btn
            self.wm_pos_grid.add_widget(p_btn)

        card_wm.add_widget(self.wm_detail_box)
        self.refresh_wm_ui()
        self.main_box.add_widget(card_wm)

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
        self.card_status = ModernCard(bg_color=(0.09, 0.09, 0.12, 1))
        self.progress_bar = ProgressBar(max=100, value=0, size_hint_y=None, height=dp(10))
        self.card_status.add_widget(self.progress_bar)
        self.status_label = Label(
            text='Siap. Hasil tersimpan di folder Download/YTClipper.',
            font_size='11.5sp',
            color=(0.75, 0.78, 0.85, 1),
            size_hint_y=None,
            height=dp(78),
            halign='center',
            valign='middle'
        )
        self.status_label.bind(size=self.status_label.setter('text_size'))
        self.card_status.add_widget(self.status_label)
        self.main_box.add_widget(self.card_status)

        self.update_badge()
        root.add_widget(self.main_box)
        return root

    def on_start(self):
        if platform == 'android':
            Clock.schedule_once(lambda dt: self.request_android_permissions(), 0.4)
            Clock.schedule_once(lambda dt: self.verify_android_network_permission(), 0.8)

    def verify_android_network_permission(self):
        """Mengecek langsung apakah kernel Android mengizinkan socket internet pada aplikasi ini."""
        def _probe():
            has_manifest_net = True
            try:
                from jnius import autoclass
                PythonActivity = autoclass('org.kivy.android.PythonActivity')
                activity = PythonActivity.mActivity
                if activity is not None:
                    pm = activity.getPackageManager()
                    pkg = activity.getPackageName()
                    res = pm.checkPermission('android.permission.INTERNET', pkg)
                    has_manifest_net = (res == 0)
            except Exception:
                pass

            if not has_manifest_net:
                Clock.schedule_once(
                    lambda dt: self.update_status(
                        'BLOKIR IZIN ANDROID: Hapus (Uninstall) aplikasi ini dulu dari HP, lalu install ulang APK baru agar izin Internet aktif!',
                        True
                    )
                )
                return

            try:
                s = socket.create_connection(('1.1.1.1', 443), timeout=3.0)
                s.close()
                Clock.schedule_once(
                    lambda dt: self.update_status('Siap (Koneksi Internet & Penyimpanan Aktif). Hasil di Download/YTClipper.', False, is_success=True)
                )
            except PermissionError:
                Clock.schedule_once(
                    lambda dt: self.update_status(
                        'BLOKIR CACHE ANDROID: Uninstall aplikasi lama dulu lalu install ulang APK baru (jangan ditimpa Update)!',
                        True
                    )
                )
            except Exception:
                pass

        threading.Thread(target=_probe, daemon=True).start()

    def request_android_permissions(self):
        if platform == 'android':
            try:
                from android.permissions import Permission, request_permissions
                perms = [
                    Permission.WRITE_EXTERNAL_STORAGE,
                    Permission.READ_EXTERNAL_STORAGE,
                ]
                for extra in ('READ_MEDIA_VIDEO', 'READ_MEDIA_IMAGES', 'READ_MEDIA_AUDIO'):
                    if hasattr(Permission, extra):
                        perms.append(getattr(Permission, extra))
                request_permissions(perms)
            except Exception:
                pass

    def format_network_error(self, prefix_label, raw_err):
        raw_str = str(raw_err)
        if 'Operation not permitted' in raw_str or 'Errno 1' in raw_str:
            return (
                'Izin Internet diblokir sistem Android! Solusi: Hapus (Uninstall) aplikasi lama terlebih dahulu, '
                'lalu instal ulang file APK terbaru (jangan pilih Perbarui/Update).'
            )
        clean = re.sub(r'\x1b\[[0-9;]*m', '', raw_str)
        clean = clean.replace("HTTPSConnection(host='www.youtube.com', port=443): ", '')
        return f'{prefix_label}: {clean[:150]}'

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
            btn.set_color((0.54, 0.22, 0.96, 1) if k == pos_key else (0.16, 0.16, 0.22, 1))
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
            self.wm_badge_lbl.color = (0.25, 0.92, 0.55, 1)
            self.wm_detail_box.opacity = 1
            self.wm_detail_box.add_widget(self.wm_text_input)
            self.wm_detail_box.add_widget(self.wm_pos_grid)
        elif self.selected_wm_mode == 'logo':
            self.wm_badge_lbl.text = 'LOGO AKTIF'
            self.wm_badge_lbl.color = (0.40, 0.85, 1.0, 1)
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
        modal = ModalView(size_hint=(0.94, 0.82), background_color=(0, 0, 0, 0.85))
        box = BoxLayout(orientation='vertical', padding=dp(12), spacing=dp(8))
        with box.canvas.before:
            Color(0.11, 0.11, 0.15, 1)
            bg_r = RoundedRectangle(pos=box.pos, size=box.size, radius=[dp(14)])
        box.bind(pos=lambda inst, val: setattr(bg_r, 'pos', val))
        box.bind(size=lambda inst, val: setattr(bg_r, 'size', val))

        hdr = BoxLayout(orientation='horizontal', size_hint_y=None, height=dp(34))
        hdr.add_widget(self.make_lbl('[b]PILIH GAMBAR LOGO (PNG / JPG)[/b]', 11.5, (0.95, 0.95, 0.98, 1), 30, True))
        btn_close = RoundedButton(text='TUTUP', font_size='11sp', bold=True, btn_color=(0.35, 0.18, 0.22, 1), radius=8, size_hint_x=None, width=dp(72))
        btn_close.bind(on_press=lambda inst: modal.dismiss())
        hdr.add_widget(btn_close)
        box.add_widget(hdr)

        start_dir = '/storage/emulated/0' if platform == 'android' and os.path.exists('/storage/emulated/0') else os.path.expanduser('~')
        fc = FileChooserIconView(path=start_dir, filters=['*.png', '*.jpg', '*.jpeg', '*.webp', '*.PNG', '*.JPG', '*.JPEG'])

        quick_row = GridLayout(cols=3, spacing=dp(6), size_hint_y=None, height=dp(34))
        for q_name, sub_p in [('Download', 'Download'), ('Pictures', 'Pictures'), ('DCIM', 'DCIM')]:
            full_q = os.path.join(start_dir, sub_p)
            q_btn = RoundedButton(text=q_name, font_size='11sp', bold=True, btn_color=(0.20, 0.20, 0.28, 1), radius=8)
            q_btn.bind(on_press=lambda inst, p=full_q: setattr(fc, 'path', p) if os.path.exists(p) else None)
            quick_row.add_widget(q_btn)
        box.add_widget(quick_row)
        box.add_widget(fc)

        btn_pick = RoundedButton(text='GUNAKAN GAMBAR TERPILIH', font_size='12sp', bold=True, btn_color=(0.04, 0.62, 0.42, 1), radius=10, size_hint_y=None, height=dp(44))

        def _confirm_logo(inst):
            if fc.selection:
                chosen = fc.selection[0]
                if os.path.isfile(chosen):
                    self.wm_logo_path = chosen
                    self.wm_logo_lbl.text = f'Logo: {os.path.basename(chosen)}'
                    self.save_wm_settings()
                    modal.dismiss()
                    self.update_status(f'Logo dipilih: {os.path.basename(chosen)}', False, is_success=True)

        btn_pick.bind(on_press=_confirm_logo)
        box.add_widget(btn_pick)
        modal.add_widget(box)
        modal.open()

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
            self.sub_badge_lbl.color = (1.0, 0.88, 0.15, 1)
            self.sub_preview_lbl.text = 'CONTOH GAYA VIRAL POP KUNING TEBAL'
            self.sub_preview_lbl.color = (1.0, 0.88, 0.15, 1)
        elif style_key == 'clean_white':
            self.sub_badge_lbl.text = 'AKTIF'
            self.sub_badge_lbl.color = (0.95, 0.96, 0.99, 1)
            self.sub_preview_lbl.text = 'Contoh Gaya Clean Minimal Putih Elegan'
            self.sub_preview_lbl.color = (0.95, 0.96, 0.99, 1)
        elif style_key == 'box_dark':
            self.sub_badge_lbl.text = 'AKTIF'
            self.sub_badge_lbl.color = (0.40, 0.85, 1.0, 1)
            self.sub_preview_lbl.text = '[ Contoh Gaya Box Gelap Ala Netflix ]'
            self.sub_preview_lbl.color = (0.85, 0.90, 0.98, 1)
        elif style_key == 'neon_cyber':
            self.sub_badge_lbl.text = 'AKTIF'
            self.sub_badge_lbl.color = (0.36, 0.92, 0.95, 1)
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

    def is_valid_youtube_url(self, url):
        return bool(re.match(r'^https?://(www\.|m\.|music\.)?(youtube\.com|youtu\.be)/.+', url.strip(), re.IGNORECASE))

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
        if not self.is_valid_youtube_url(url):
            self.update_status('Tautan tidak valid! Gunakan link youtube.com atau youtu.be.', True)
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

    def _extract_json3_subtitles(self, url):
        client_profiles = [
            ['android', 'web'],
            None,
            ['tv_embedded', 'mweb'],
        ]
        last_err = None
        for clients in client_profiles:
            ydl_opts = {
                'skip_download': True,
                'ignore_no_formats_error': True,
                'check_formats': False,
                'writesubtitles': True,
                'writeautomaticsub': True,
                'subtitleslangs': ['id', 'en'],
                'socket_timeout': 25,
                'retries': 3,
                'logger': LiveLogger(lambda m: None),
            }
            if clients is not None:
                ydl_opts['extractor_args'] = {'youtube': {'player_client': clients}}
            try:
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
                        for tracks in list(subs.values()) + list(auto_subs.values()):
                            if tracks:
                                chosen_tracks = tracks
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
                    return title, duration, raw_data
            except Exception as e:
                last_err = e
                if 'tidak memiliki subtitle' in str(e):
                    raise
        raise last_err or RuntimeError('Gagal mengambil data transkrip YouTube.')

    def fetch_transcript_text(self, url):
        title, duration, raw_data = self._extract_json3_subtitles(url)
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
            'User-Agent': 'YTClipperPro/2.4'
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
            friendly_msg = self.format_network_error('Gagal AI', e)
            Clock.schedule_once(lambda dt: self.fail_ai_ui(friendly_msg))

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
        if not self.is_valid_youtube_url(url):
            self.update_status('Tautan tidak valid! Gunakan link youtube.com atau youtu.be.', True)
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

        wm_cfg = (
            self.selected_wm_mode,
            self.selected_wm_pos,
            self.wm_text_input.text.strip(),
            self.wm_logo_path
        )
        threading.Thread(
            target=self.run_ytdlp,
            args=(url, start, end, s_sec, e_sec, is_cutting, self.selected_format, self.selected_ratio, self.selected_sub_style, wm_cfg, prefix),
            daemon=True
        ).start()

    def ffmpeg_has_ass(self):
        if self._ffmpeg_ass_supported is not None:
            return self._ffmpeg_ass_supported
        try:
            proc = subprocess.run(['ffmpeg', '-hide_banner', '-filters'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            out = (proc.stdout + proc.stderr).decode('utf-8', errors='ignore')
            self._ffmpeg_ass_supported = (' ass ' in out) or (' subtitles ' in out)
        except Exception:
            self._ffmpeg_ass_supported = False
        return self._ffmpeg_ass_supported

    def run_ffmpeg_encode(self, in_args, filter_args, map_args, final_path):
        cmd = [
            'ffmpeg', '-y',
            *in_args,
            *filter_args,
            *map_args,
            '-c:v', 'libx264',
            '-preset', 'ultrafast',
            '-crf', '23',
            '-pix_fmt', 'yuv420p',
            '-c:a', 'aac',
            '-b:a', '128k',
            '-movflags', '+faststart',
            final_path
        ]
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return proc.returncode == 0 and os.path.exists(final_path)

    def fetch_timed_subtitles(self, url, offset_sec=0, end_sec=None):
        try:
            _, _, raw_data = self._extract_json3_subtitles(url)
        except Exception:
            return []

        try:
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
                    c_st = st + c_i * step
                    c_en = st + (c_i + 1) * step
                    final_cues.append((round(c_st, 2), round(c_en, 2), ch))
            else:
                final_cues.append((round(st, 2), round(en, 2), txt))

        return final_cues

    def fmt_srt_time(self, sec):
        ms = int(round((sec - int(sec)) * 1000))
        total = int(sec)
        s = total % 60
        m = (total // 60) % 60
        h = total // 3600
        return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}'

    def fmt_ass_time(self, sec):
        cs = int(round((sec - int(sec)) * 100))
        total = int(sec)
        s = total % 60
        m = (total // 60) % 60
        h = total // 3600
        return f'{h:d}:{m:02d}:{s:02d}.{cs:02d}'

    def write_srt_file(self, cues, srt_path):
        lines = []
        for idx, (st, en, txt) in enumerate(cues, start=1):
            lines.append(f'{idx}\n{self.fmt_srt_time(st)} --> {self.fmt_srt_time(en)}\n{txt}\n')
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
            '[Script Info]\n'
            'ScriptType: v4.00+\n'
            f'PlayResX: {width}\n'
            f'PlayResY: {height}\n'
            'WrapStyle: 0\n\n'
            '[V4+ Styles]\n'
            'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, '
            'Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, '
            'Alignment, MarginL, MarginR, MarginV, Encoding\n'
            f'Style: Default,Arial,{fsize},{prim},&H000000FF,{outl},{back},{bold_flag},0,0,0,100,100,0,0,'
            f'{border_style},{out_w},{shad_w},2,45,45,{margin_v},1\n\n'
            '[Events]\n'
            'Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n'
        )
        events_lines = []
        for st, en, txt in cues:
            disp = txt.upper() if upper else txt
            disp = disp.replace('\\', '').replace('{', '(').replace('}', ')')
            events_lines.append(f'Dialogue: 0,{self.fmt_ass_time(st)},{self.fmt_ass_time(en)},Default,,0,0,0,,{disp}')
        with open(ass_path, 'w', encoding='utf-8') as f:
            f.write(header + '\n'.join(events_lines) + '\n')

    def _create_safe_core_label(self, text, font_size, fg_col, out_col, max_w=None):
        kwargs = {
            'text': text,
            'font_size': font_size,
            'bold': True,
            'color': fg_col,
            'halign': 'center',
        }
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

    def render_subtitle_pngs(self, cues, style_key, width, height, temp_dir, temp_tag):
        done_evt = threading.Event()
        rendered = []

        style_cfg = {
            'viral_yellow': ((1.0, 0.90, 0.05, 1.0), (0.0, 0.0, 0.0, 1.0), True),
            'clean_white': ((1.0, 1.0, 1.0, 1.0), (0.06, 0.06, 0.08, 1.0), False),
            'box_dark': ((1.0, 1.0, 1.0, 1.0), (0.0, 0.0, 0.0, 0.9), False),
            'neon_cyber': ((0.36, 0.92, 0.96, 1.0), (0.55, 0.24, 1.0, 1.0), True),
        }
        fg_col, out_col, upper = style_cfg.get(style_key, style_cfg['clean_white'])
        fsize = max(24, int(min(width, height) * 0.052))
        max_w = int(width * 0.84)

        def _render_on_main(dt):
            try:
                for idx, (st, en, txt) in enumerate(cues):
                    disp = txt.upper() if upper else txt
                    png_path = os.path.join(temp_dir, f'{temp_tag}sub_{idx}.png')
                    lbl = self._create_safe_core_label(disp, fsize, fg_col, out_col, max_w=max_w)
                    if lbl.texture:
                        lbl.texture.save(png_path, flipped=False)
                        pw, ph = lbl.texture.size
                        rendered.append((st, en, png_path, pw, ph))
            except Exception:
                pass
            finally:
                done_evt.set()

        Clock.schedule_once(_render_on_main)
        done_evt.wait(timeout=20.0)
        return rendered

    def render_watermark_png(self, wm_text, width, height, temp_dir, temp_tag):
        done_evt = threading.Event()
        result = []
        fsize = max(18, int(min(width, height) * 0.036))

        def _render_wm(dt):
            try:
                png_path = os.path.join(temp_dir, f'{temp_tag}wm_text.png')
                lbl = self._create_safe_core_label(
                    wm_text,
                    fsize,
                    (1.0, 1.0, 1.0, 0.85),
                    (0.0, 0.0, 0.0, 0.85),
                    max_w=None
                )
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
            wm_png = self.render_watermark_png(wm_text, out_w, out_h, temp_dir, temp_tag)
            if wm_png and os.path.exists(wm_png):
                in_args.extend(['-i', wm_png])
                fc_parts.append(f'[{last_v}][{next_idx}:v]overlay={overlay_xy}[vwm]')
                return 'vwm'
        elif wm_mode == 'logo' and wm_logo_path and os.path.isfile(wm_logo_path):
            in_args.extend(['-i', wm_logo_path])
            target_logo_w = max(56, (int(out_w * 0.20) // 2) * 2)
            fc_parts.append(f'[{next_idx}:v]scale={target_logo_w}:-2[wmlogo]')
            fc_parts.append(f'[{last_v}][wmlogo]overlay={overlay_xy}[vwm]')
            return 'vwm'
        return last_v

    def get_target_dimensions(self, fmt, ratio, src_w, src_h):
        base_short = 1080 if fmt == '1080p' else (480 if fmt == '480p' else 720)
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
        out_w, out_h = self.get_target_dimensions(fmt, ratio, src_w, src_h)
        trim_args = ['-ss', str(s_sec), '-t', str(max(1, e_sec - s_sec))] if is_cutting else []

        if ratio == '9:16_blur':
            base_chain = (
                f'[0:v]scale={out_w}:{out_h}:force_original_aspect_ratio=increase,crop={out_w}:{out_h},boxblur=10:1[bg];'
                f'[0:v]scale={out_w}:{out_h}:force_original_aspect_ratio=decrease[fg];'
                f'[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1'
            )
        elif ratio == '9:16_crop':
            base_chain = f'[0:v]scale={out_w}:{out_h}:force_original_aspect_ratio=increase,crop={out_w}:{out_h},setsar=1'
        elif ratio == '16:9':
            base_chain = (
                f'[0:v]scale={out_w}:{out_h}:force_original_aspect_ratio=increase,crop={out_w}:{out_h},boxblur=10:1[bg];'
                f'[0:v]scale={out_w}:{out_h}:force_original_aspect_ratio=decrease[fg];'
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
            ok = self.run_ffmpeg_encode(
                in_args,
                ['-filter_complex', ';'.join(fc_parts)],
                ['-map', f'[{final_v}]', '-map', '0:a?'],
                final_path
            )
            if ok:
                return f'{out_w}x{out_h} MP4'

        if has_cues:
            png_cues = self.render_subtitle_pngs(cues[:50], sub_style, out_w, out_h, temp_dir, temp_tag)
            if png_cues:
                in_args = [*trim_args, '-i', downloaded_file]
                fc_parts = [f'{base_chain}[v0]']
                last_v = 'v0'
                y_pos = int(out_h * 0.78)
                for idx, (st, en, png_p, pw, ph) in enumerate(png_cues):
                    in_args.extend(['-i', png_p])
                    inp_idx = idx + 1
                    nxt_v = f'v{inp_idx}'
                    if sub_style == 'box_dark':
                        bx_v = f'bx{inp_idx}'
                        fc_parts.append(
                            f"[{last_v}]drawbox=x=(iw-{pw})/2-16:y={y_pos}-{ph}//2-10:w={pw}+32:h={ph}+20:"
                            f"color=black@0.75:t=fill:enable='between(t,{st},{en})'[{bx_v}]"
                        )
                        last_v = bx_v
                    fc_parts.append(
                        f"[{last_v}][{inp_idx}:v]overlay=x=(W-w)/2:y={y_pos}-h/2:enable='between(t,{st},{en})'[{nxt_v}]"
                    )
                    last_v = nxt_v

                final_v = self.append_watermark_filter(in_args, fc_parts, last_v, wm_cfg, out_w, out_h, temp_dir, temp_tag)
                ok = self.run_ffmpeg_encode(
                    in_args,
                    ['-filter_complex', ';'.join(fc_parts)],
                    ['-map', f'[{final_v}]', '-map', '0:a?'],
                    final_path
                )
                if ok:
                    return f'{out_w}x{out_h} MP4'

        in_args = [*trim_args, '-i', downloaded_file]
        fc_parts = [f'{base_chain}[vbase]']
        final_v = self.append_watermark_filter(in_args, fc_parts, 'vbase', wm_cfg, out_w, out_h, temp_dir, temp_tag)
        ok = self.run_ffmpeg_encode(
            in_args,
            ['-filter_complex', ';'.join(fc_parts)],
            ['-map', f'[{final_v}]', '-map', '0:a?'],
            final_path
        )
        if not ok:
            raise RuntimeError('Gagal merender rasio/subtitle/watermark pada perangkat.')
        return f'{out_w}x{out_h} MP4'

    def run_ytdlp(self, url, start, end, s_sec, e_sec, is_cutting, fmt, ratio, sub_style, wm_cfg, prefix):
        base_dir = '/storage/emulated/0/Download/YTClipper' if platform == 'android' else os.path.expanduser('~/Downloads/YTClipper')
        os.makedirs(base_dir, exist_ok=True)

        wm_mode, wm_pos, wm_text, wm_logo_path = wm_cfg
        has_wm = (wm_mode == 'text' and bool(wm_text)) or (wm_mode == 'logo' and bool(wm_logo_path) and os.path.isfile(wm_logo_path))

        temp_tag = f'_tmp_{int(time.time())}_'
        res_tag = f'[{fmt.upper()}]'
        ratio_tag = '' if (ratio == 'asli' or fmt == 'm4a') else f' [{ratio.replace(":", "x").upper()}]'
        sub_tag = '' if (sub_style == 'none' or fmt == 'm4a') else ' [SUB]'
        wm_tag = '' if (not has_wm or fmt == 'm4a') else ' [WM]'

        sub_cues = []
        if sub_style != 'none':
            try:
                self.log_to_ui('Mengambil teks subtitle otomatis...')
                sub_cues = self.fetch_timed_subtitles(url, s_sec if is_cutting else 0, e_sec if is_cutting else None)
                if sub_cues:
                    self.log_to_ui(f'Subtitle ditemukan ({len(sub_cues)} baris)...')
                else:
                    self.log_to_ui('Video tanpa subtitle, melanjutkan proses...')
            except Exception:
                sub_cues = []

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
        src_w, src_h = 0, 0
        actual_res_label = 'Audio M4A' if fmt == 'm4a' else fmt.upper()
        last_error = None

        for idx, clients in enumerate(client_profiles):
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
                        src_w = info.get('width') or 0
                        src_h = info.get('height') or 0
                        if src_w and src_h:
                            actual_res_label = f'{src_w}x{src_h} MP4'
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
            friendly_msg = self.format_network_error('Gagal', last_error)
            Clock.schedule_once(lambda dt: self.finish_ui(friendly_msg, True, 0))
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

                if sub_cues:
                    self.write_srt_file(sub_cues, os.path.splitext(final_path)[0] + '.srt')

            elif ratio != 'asli' or (sub_style != 'none' and bool(sub_cues)) or has_wm:
                self.log_to_ui('Merender rasio, subtitle & watermark via FFmpeg...')
                desired_name = f'{prefix}{base_title} {res_tag}{ratio_tag}{sub_tag}{wm_tag}{cut_suffix}.mp4'
                final_path = self.make_unique_path(base_dir, desired_name)
                actual_res_label = self.process_video_with_effects(
                    downloaded_file, final_path, fmt, ratio, sub_style, sub_cues, wm_cfg,
                    is_cutting, s_sec, e_sec, src_w, src_h, base_dir, temp_tag
                )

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
        self.dl_btn.text = 'MULAI UNDUH SEKARANG'
        self.progress_bar.value = prog_val
        self.update_status(msg, is_error, is_success=not is_error)


if __name__ == '__main__':
    YTClipperProAI().run()