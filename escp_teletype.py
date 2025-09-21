# -----------------------------------------------------------
# ESC/P Teletype
# Damien Taylor - 2025
# 


import sys, os, platform, subprocess, threading, time
from datetime import datetime
from typing import Optional, List

from PySide6.QtGui import QIcon
from PySide6.QtCore import Qt, QThread, Signal, Slot
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox, QLineEdit,
    QPushButton, QCheckBox, QTextEdit, QGroupBox, QFormLayout, QMessageBox
)

import feedparser # RSS/Atom parser

if platform.system() == "Windows":
    try:
        import win32print
    except Exception:
        win32print = None

# --- ESC/P helpers ---------------------------------------------------------
# byte helpers for Epson control sequences.
ESC = b'\x1B'

def escp_init(): return ESC + b'@'
def escp_bold(on): return ESC + (b'E' if on else b'F')
def escp_underline(on): return ESC + b'-' + (b'\x01' if on else b'\x00')
def escp_condensed(on): return b'\x0F' if on else b'\x12'
def escp_form_feed(): return b'\x0C'

# Convert a Python string into the raw bytes the printer expects.
# latin-1 is a safe default for 8-bit ESC/P gear. Replace unknowns.
def escp_line_bytes(text: str, encoding="latin-1", add_crlf=True):
    data = text.encode(encoding, errors="replace")
    if add_crlf:
        data += b'\r\n' # a lot of dot-matrix printers like CR+LF explicitly
    return data

# --- printing mechanism ---------------------
class PrinterBackend:
    def __init__(self, printer_name: Optional[str] = None):
        self.printer_name = printer_name

    def available_printers(self) -> List[str]:
        # poll devices win
        if platform.system() == "Windows" and win32print:
            flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
            try:
                plist = win32print.EnumPrinters(flags)
            except Exception:
                return []
            return [p[2] for p in plist]
        else:
            # unix-like poll
            try:
                out = subprocess.check_output(["lpstat", "-p"], stderr=subprocess.STDOUT, text=True)
                names = []
                for line in out.splitlines():
                    if line.startswith("printer "):
                        parts = line.split()
                        if len(parts) >= 2:
                            names.append(parts[1])
                return names
            except Exception:
                return []

    def send_raw(self, data: bytes) -> None:
        # win raw printer
        if platform.system() == "Windows":
            if not win32print:
                raise RuntimeError("pywin32 not installed")
            printer = self.printer_name or win32print.GetDefaultPrinter()
            hPrinter = win32print.OpenPrinter(printer)
            try:
                job = win32print.StartDocPrinter(hPrinter, 1, ("ESC-P line", None, "RAW"))
                try:
                    win32print.StartPagePrinter(hPrinter)
                    win32print.WritePrinter(hPrinter, data)
                    win32print.EndPagePrinter(hPrinter)
                finally:
                    win32print.EndDocPrinter(hPrinter)
            finally:
                win32print.ClosePrinter(hPrinter)
        else:
            # unix-like same
            cmd = ["lp", "-o", "raw"]
            if self.printer_name:
                cmd += ["-d", self.printer_name]
            subprocess.run(cmd, input=data, check=True)

# --- Background fetcher that emits lines from an RSS/JSON feed -------------
class FeedPoller(QThread):
    # print and log
    lineReady = Signal(str)
    logMsg = Signal(str)

    def __init__(self, url: str, interval_sec: int):
        super().__init__()
        self.url = url
        self.interval = max(5, int(interval_sec))
        self._stop = False
        self._seen = set()

    def stop(self):
        # Soft stop signal — the run() loop checks this between sleeps
        self._stop = True

    def run(self):
        # This loop wakes up every second, and every "interval" it polls the URL.
        while not self._stop:
            try:
                # If it looks like a plain JSON array, treat each item as a line.
                if self.url.lower().endswith(".json"):
                    import urllib.request, json as _json
                    with urllib.request.urlopen(self.url) as resp:
                        arr = _json.loads(resp.read().decode("utf-8", "replace"))
                    if isinstance(arr, list):
                        for item in arr:
                            key = str(item)
                            if key not in self._seen:
                                self._seen.add(key)
                                self.lineReady.emit(key)
                else:
                    # otherwise assume RSS/Atom and grab title/summary
                    feed = feedparser.parse(self.url)
                    for e in feed.entries:
                        key = getattr(e, "id", None) or getattr(e, "link", None) or getattr(e, "title", "")
                        if key not in self._seen:
                            self._seen.add(key)
                            line = getattr(e, "title", "") or getattr(e, "summary", "")
                            self.lineReady.emit(line)
            except Exception as e:
                # log failure and move on
                self.logMsg.emit(f"[Feed error] {e}")
                # Sleep for 1 second at a time so stop() responds
            for _ in range(self.interval):
                if self._stop: break
                time.sleep(1)


# --- HTTP server to accept POST /line ---------------------
class HttpIngestThread(QThread):
    # logging
    logMsg = Signal(str)
    lineReady = Signal(str)
    

    def __init__(self, host: str, port: int, token: Optional[str]):
        super().__init__()
        self.host = host
        self.port = port
        self.token = token

    def run(self):
        # Spin up Flask dev server
        from flask import Flask, request, jsonify
        app = Flask(__name__)

        @app.post("/line")
        def post_line():
            # nasty token auth
            if self.token and request.headers.get("X-Token") != self.token:
                return jsonify({"error": "unauthorized"}), 401
            data = request.get_json(silent=True) or {}
            text = data.get("text", "")
            if not isinstance(text, str) or not text.strip():
                return jsonify({"error": "missing text"}), 400
            self.lineReady.emit(text.strip())
            return jsonify({"status": "ok"}), 200

        self.logMsg.emit(f"[HTTP] listening on http://{self.host}:{self.port}/line (token={'set' if self.token else 'none'})")
        app.run(host=self.host, port=self.port)

# --- main window  ----------------------------
class MainWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ESC/P Teletype")
        self.backend = PrinterBackend()
        self.feedThread: Optional[FeedPoller] = None
        self.httpThread: Optional[HttpIngestThread] = None
        self.current_init_sent = False
        self._build_ui()

        

    def _build_ui(self):
        v = QVBoxLayout(self)

        # --- Printer controls group ---------------------------------------
        grp_p = QGroupBox("Printer Controls")
        form = QFormLayout()
        self.cmb_prn = QComboBox()
        for n in self.backend.available_printers():
            self.cmb_prn.addItem(n)
        self.cmb_enc = QComboBox(); self.cmb_enc.addItems(["latin-1","cp437","utf-8"])
        self.chk_bold = QCheckBox("Bold")
        self.chk_under = QCheckBox("Underline")
        self.chk_cond = QCheckBox("Condensed")
        btn_init = QPushButton("Init (ESC @) [Soft reset printer]"); btn_init.clicked.connect(self.on_init)
        btn_ff = QPushButton("FF (Form Feed)"); btn_ff.clicked.connect(self.on_ff)
        form.addRow("Printer:", self.cmb_prn)
        form.addRow("Encoding:", self.cmb_enc)
        form.addRow(self.chk_bold, self.chk_under)
        form.addRow(self.chk_cond)
        row_btns = QHBoxLayout(); row_btns.addWidget(btn_init); row_btns.addWidget(btn_ff)
        form.addRow(row_btns)
        grp_p.setLayout(form)
        v.addWidget(grp_p)

        # --- Send & ingest group -----------------------------------------
        grp_s = QGroupBox("Send && Ingest") #double ampersand for qt
        lay = QVBoxLayout()

        # manual line send row
        row = QHBoxLayout()
        self.txt_line = QLineEdit(); self.txt_line.setPlaceholderText("Type a line and press Send or Enter")
        btn_send = QPushButton("Send Line"); btn_send.clicked.connect(self.on_send_line)
        self.txt_line.returnPressed.connect(self.on_send_line)
        row.addWidget(self.txt_line); row.addWidget(btn_send)
        lay.addLayout(row)

        # feed row
        row2 = QHBoxLayout()
        self.txt_feed = QLineEdit(); self.txt_feed.setPlaceholderText("RSS/Atom URL or .json URL")
        self.txt_int = QLineEdit("30"); self.txt_int.setFixedWidth(60)
        btn_start_feed = QPushButton("Start Feed"); btn_stop_feed = QPushButton("Stop Feed"); btn_stop_feed.setEnabled(False)
        btn_start_feed.clicked.connect(lambda: self.on_feed(start=True, btn_start=btn_start_feed, btn_stop=btn_stop_feed))
        btn_stop_feed.clicked.connect(lambda: self.on_feed(start=False, btn_start=btn_start_feed, btn_stop=btn_stop_feed))
        row2.addWidget(QLabel("Feed URL:")); row2.addWidget(self.txt_feed)
        row2.addWidget(QLabel("Interval (s):")); row2.addWidget(self.txt_int)
        row2.addWidget(btn_start_feed); row2.addWidget(btn_stop_feed)
        lay.addLayout(row2)

        # http ingest row
        row3 = QHBoxLayout()
        self.txt_host = QLineEdit("127.0.0.1"); self.txt_host.setFixedWidth(120)
        self.txt_port = QLineEdit("8787"); self.txt_port.setFixedWidth(70)
        self.txt_tok = QLineEdit(""); self.txt_tok.setFixedWidth(150)
        btn_http_start = QPushButton("Start HTTP"); btn_http_stop = QPushButton("Stop HTTP"); btn_http_stop.setEnabled(False)
        self.chk_lan = QCheckBox("Allow LAN access")
        self.chk_lan.stateChanged.connect(self.on_allow_lan_toggled)
        btn_http_start.clicked.connect(lambda: self.on_http(start=True, btn_start=btn_http_start, btn_stop=btn_http_stop))
        btn_http_stop.clicked.connect(lambda: self.on_http(start=False, btn_start=btn_http_start, btn_stop=btn_http_stop))
        row3.addWidget(QLabel("host")); row3.addWidget(self.txt_host)
        row3.addWidget(QLabel("port")); row3.addWidget(self.txt_port)
        row3.addWidget(QLabel("token")); row3.addWidget(self.txt_tok)
        row3.addWidget(self.chk_lan) 
        row3.addWidget(btn_http_start); row3.addWidget(btn_http_stop)
        lay.addLayout(row3)
        

        grp_s.setLayout(lay)
        v.addWidget(grp_s)

        # log pane
        self.log = QTextEdit(); self.log.setReadOnly(True)
        v.addWidget(self.log)

    def backend_with_selection(self) -> PrinterBackend:
        # use selected printer
        name = self.cmb_prn.currentText().strip() or None
        return PrinterBackend(name)

    def append_log(self, msg: str):
        # log line timestamper
        self.log.append(f"{datetime.now().strftime('%H:%M:%S')}  {msg}")

    def send_bytes(self, b: bytes):
        try:
            self.backend_with_selection().send_raw(b)
        except Exception as e:
            self.append_log(f"[Print error] {e}")

    def apply_modes(self) -> bytes:
        # Build sequence for altered typeface
        seq = b''
        seq += escp_bold(self.chk_bold.isChecked())
        seq += escp_underline(self.chk_under.isChecked())
        seq += escp_condensed(self.chk_cond.isChecked())
        return seq
    
    

    @Slot()
    def on_send_line(self):
        # Grab the text box, bail if empty
        text = self.txt_line.text().strip()
        if not text: return
        enc = self.cmb_enc.currentText() or "latin-1"
        payload = b''
        if not self.current_init_sent:
            payload += escp_init()
            self.current_init_sent = True
        payload += self.apply_modes()
        payload += escp_line_bytes(text, enc, add_crlf=True)
        self.send_bytes(payload)
        self.append_log(f"> {text}")
        self.txt_line.clear()

    @Slot()
    def on_init(self):
        # Manual reset button: sends ESC @
        self.send_bytes(escp_init())
        self.append_log("[Init] ESC @ sent")

    @Slot()
    def on_ff(self):
        # Old-school page eject
        self.send_bytes(escp_form_feed())
        self.append_log("[Form Feed] FF sent")

    def on_allow_lan_toggled(self, state):
        allow = bool(state)
        port = self.txt_port.text().strip()
        if allow:
        # switch between external and internal network listener - external listener 0.0.0.0 is locked
         self.txt_host.setText("0.0.0.0")
         self.txt_host.setReadOnly(True)
         self.append_log(f"[HTTP] LAN access enabled. Ensure TCP {port} is open on OS firewall - You must set a token!")
        else:
         self.txt_host.setReadOnly(False)
         self.txt_host.setText("127.0.0.1")
         self.append_log("[HTTP] LAN access disabled. Send to 127.0.0.1 - Token use is optional.")

    def on_feed(self, start: bool, btn_start: QPushButton, btn_stop: QPushButton):
        # Start/stop the background feed poller thread
        if start:
            if self.feedThread is not None:
                self.append_log("Feed already running")
                return
            url = self.txt_feed.text().strip()
            if not url:
                self.append_log("Enter a Feed URL")
                return
            try:
                interval = int(self.txt_int.text().strip() or "30")
            except ValueError:
                interval = 30
            self.feedThread = FeedPoller(url, interval)
            self.feedThread.lineReady.connect(self._ingest_line)
            self.feedThread.logMsg.connect(self.append_log)
            self.feedThread.start()
            btn_start.setEnabled(False); btn_stop.setEnabled(True)
            self.txt_feed.setReadOnly(True); self.txt_int.setReadOnly(True)
            self.append_log(f"[Feed] started: {url} every {interval}s")
        else:
            if self.feedThread:
                self.feedThread.stop()           # signal loop to exit
                self.feedThread.wait(3000)       # wait up to 3s for clean exit
                if self.feedThread.isRunning():  # last resort if stubborn
                    self.feedThread.terminate()
                    self.feedThread.wait()
                self.feedThread = None
            btn_start.setEnabled(True); btn_stop.setEnabled(False)
            self.txt_feed.setReadOnly(False); self.txt_int.setReadOnly(False)
            self.append_log("[Feed] stopped")

    def _ingest_line(self, line: str):
        # Print immediately
        enc = self.cmb_enc.currentText() or "latin-1"
        payload = b''
        if not self.current_init_sent:
            payload += escp_init()
            self.current_init_sent = True
        payload += self.apply_modes()
        payload += escp_line_bytes(line, enc, add_crlf=True)
        self.send_bytes(payload)
        self.append_log(f"[Ingest] {line}")

    def on_http(self, start: bool, btn_start: QPushButton, btn_stop: QPushButton):
        # Start/stop the Flask dev server thread that accepts POST /line
        if start:
            #Enforce token setting for LAN
            if self.chk_lan.isChecked() and not (self.txt_tok.text().strip()):
             QMessageBox.warning(
              self, "Security Warning",
               "LAN access requires a token.\nSet a token or disable 'Allow LAN access'."
             )
             return
            if self.httpThread is not None:
                self.append_log("HTTP already running")
                return
            host = self.txt_host.text().strip() or "127.0.0.1"
            try:
                port = int(self.txt_port.text().strip() or "8787")
            except ValueError:
                port = 8787
            token = self.txt_tok.text().strip() or None
            self.httpThread = HttpIngestThread(host, port, token)
            self.httpThread.logMsg.connect(self.append_log)
            self.httpThread.lineReady.connect(self._ingest_line)
            self.httpThread.start()
            btn_start.setEnabled(False); btn_stop.setEnabled(True)
            self.txt_host.setReadOnly(True); self.txt_port.setReadOnly(True); self.txt_tok.setReadOnly(True)
        else:
            if self.httpThread:
                # Flask dev server cannot be cleanly stopped; close app to end process.
                self.append_log("[HTTP] will stop when app closes")
                self.httpThread = None
            btn_start.setEnabled(True); btn_stop.setEnabled(False)
            self.txt_host.setReadOnly(False); self.txt_port.setReadOnly(False); self.txt_tok.setReadOnly(False)

            

    def closeEvent(self, e):
        # Stop feed thread cleanly on window close
        if self.feedThread:
            self.feedThread.stop()
            self.feedThread.wait(3000)
            if self.feedThread.isRunning():
                self.feedThread.terminate()
                self.feedThread.wait()
            self.feedThread = None
        # Try to stop HTTP thread if running
        if getattr(self, "httpThread", None) and self.httpThread.isRunning():
            self.httpThread.terminate()
            self.httpThread.wait()
            self.httpThread = None
        super().closeEvent(e)

# --- App bootstrap ---------------------------------------------------------

def main():
    app = QApplication(sys.argv)
    app.setWindowIcon(QIcon("printer.png"))
    w = MainWindow()
    w.resize(800, 600)
    w.show()
    sys.exit(app.exec())

if __name__ == "__main__":
    main()