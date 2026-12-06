"""Make one user-selected file available to the ALPHA guest for this session."""

from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import secrets
import shutil
from threading import Thread


class _FileRequest(BaseHTTPRequestHandler):
    def __init__(self, *args, file, route, **kwargs):
        self.file = file
        self.route = route
        super().__init__(*args, **kwargs)

    def do_GET(self):
        if self.path != self.route:
            self.send_error(404)
            return
        try:
            stream = self.file.open("rb")
        except OSError:
            self.send_error(404)
            return
        with stream:
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(os.fstat(stream.fileno()).st_size))
            self.end_headers()
            try:
                shutil.copyfileobj(stream, self.wfile)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def log_message(self, *args):
        pass


class HostFile:
    def __init__(self, path):
        self.file = Path(path).resolve(strict=True)
        if not self.file.is_file():
            raise ValueError("请选择一个文件。")
        self.route = "/" + secrets.token_urlsafe(18)
        handler = partial(_FileRequest, file=self.file, route=self.route)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        self.thread.start()

    def guest_url(self, gateway="10.0.2.2"):
        return f"http://{gateway}:{self.server.server_port}{self.route}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
