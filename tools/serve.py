#!/usr/bin/env python3
"""作品サイトのプレビュー用サーバー（スマホから見て、スマホから直していくためのもの）

- 見られるのは、自分の Tailscale の端末（100.64.0.0/10・fd7a:115c:a1e0::/48）と、この PC 自身だけ。ほかは 403
- 配るのは index.html・slides.html と assets/ の中だけ（.git・作業用のメモ・退避ファイルは出さない）
- HTML は毎回いちばん新しいものを返す。ファイルが変わったら自動で読み直す小さなスクリプトを、配るときにだけ足す
  （index.html 本体には何も書き込まない）
- 動画をスマホで再生・早送りできるよう、部分的な読み込み（Range）に対応

使い方：python3 -I tools/serve.py [--port 8770]
常駐させる設定：~/.config/systemd/user/portfolio-preview.service（SITE_GUIDE.md の「スマホで見る」）
"""
import argparse
import email.utils
import hashlib
import ipaddress
import mimetypes
import os
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(ROOT, 'assets')
PAGES = {'/': 'index.html', '/index.html': 'index.html', '/slides.html': 'slides.html'}
ALLOWED = [ipaddress.ip_network(n) for n in ('100.64.0.0/10', 'fd7a:115c:a1e0::/48', '127.0.0.0/8', '::1/128')]
for ext, typ in (('.mp4', 'video/mp4'), ('.webm', 'video/webm'), ('.svg', 'image/svg+xml'), ('.woff2', 'font/woff2'), ('.webp', 'image/webp')):
    mimetypes.add_type(typ, ext)

# 配るときにだけ足すスクリプト：ファイルが変わったら読み直し、読み直す前のスクロール位置に戻す
RELOAD = '''<script>
/* プレビュー用（tools/serve.py が配るときにだけ足す。index.html 本体には入っていない）
   ・ファイルが変わったら自動で読み直す（1.5 秒ごとに確認。画面を見ていないときは確認しない）
   ・読み直す前のスクロール位置に戻す */
(()=>{
  const K='__preview_y';
  try{
    const y=+sessionStorage.getItem(K);sessionStorage.removeItem(K);
    if(y>0){const back=()=>scrollTo(0,y);requestAnimationFrame(()=>requestAnimationFrame(back));addEventListener('load',back,{once:true})}
  }catch(e){}
  let v=null,busy=false;
  const tick=async()=>{
    if(document.hidden||busy)return;busy=true;
    try{
      const t=await (await fetch('__ver',{cache:'no-store'})).text();  /* 相対パス：T3 Code のプレビュー経由（前に道筋が付く）でも届くように */
      if(v&&t!==v){try{sessionStorage.setItem(K,String(Math.round(scrollY)))}catch(e){}location.reload();return}
      v=t;
    }catch(e){}
    busy=false;
  };
  setInterval(tick,1500);document.addEventListener('visibilitychange',tick);tick();
})();
</script>
'''.encode('utf-8')


def version():
    """index.html・slides.html・assets/ の中のファイルの更新日時と大きさから作る短い印（どれかが変わると変わる）"""
    h = hashlib.sha1()
    for name in ('index.html', 'slides.html'):
        p = os.path.join(ROOT, name)
        if os.path.isfile(p):
            st = os.stat(p)
            h.update(f'{name}:{st.st_mtime_ns}:{st.st_size};'.encode())
    for dp, dns, fns in os.walk(ASSETS):
        dns[:] = sorted(d for d in dns if not d.startswith('.'))
        for f in sorted(fns):
            if f.startswith('.'):
                continue
            try:
                st = os.stat(os.path.join(dp, f))
            except OSError:
                continue
            h.update(f'{os.path.relpath(dp, ASSETS)}/{f}:{st.st_mtime_ns}:{st.st_size};'.encode())
    return h.hexdigest()[:16]


class Handler(BaseHTTPRequestHandler):
    server_version = 'portfolio-preview'
    sys_version = ''
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *args):  # 1件ずつの記録は出さない（エラーだけ systemd の記録に残る）
        pass

    def allowed(self):
        try:
            ip = ipaddress.ip_address(self.client_address[0].split('%')[0])
        except ValueError:
            return False
        if ip.version == 6 and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        return any(ip in n for n in ALLOWED)

    def do_GET(self):
        self.route(head=False)

    def do_HEAD(self):
        self.route(head=True)

    def send_bytes(self, code, data, ctype, head, cache='no-store', extra=()):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', cache)
        self.send_header('X-Content-Type-Options', 'nosniff')
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        if not head:
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def route(self, head):
        if not self.allowed():
            return self.send_bytes(403, b'forbidden\n', 'text/plain; charset=utf-8', head)
        path = unquote(urlsplit(self.path).path)
        if path == '/__ver':
            return self.send_bytes(200, version().encode(), 'text/plain; charset=utf-8', head)
        if path in PAGES:
            fp = os.path.join(ROOT, PAGES[path])
            if not os.path.isfile(fp):
                return self.send_bytes(404, b'not found\n', 'text/plain; charset=utf-8', head)
            with open(fp, 'rb') as f:
                data = f.read()
            i = data.rfind(b'</body>')
            data = data[:i] + RELOAD + data[i:] if i >= 0 else data + RELOAD
            return self.send_bytes(200, data, 'text/html; charset=utf-8', head)
        if path.startswith('/assets/'):
            parts = path.split('/')[1:]
            if all(p and not p.startswith('.') for p in parts):
                fp = os.path.realpath(os.path.join(ROOT, *parts))
                if fp.startswith(ASSETS + os.sep) and os.path.isfile(fp):
                    return self.send_file(fp, head)
        return self.send_bytes(404, b'not found\n', 'text/plain; charset=utf-8', head)

    def send_file(self, fp, head):
        st = os.stat(fp)
        size = st.st_size
        etag = f'"{st.st_mtime_ns:x}-{size:x}"'
        ctype = mimetypes.guess_type(fp)[0] or 'application/octet-stream'
        common = [('ETag', etag), ('Last-Modified', email.utils.formatdate(st.st_mtime, usegmt=True)),
                  ('Accept-Ranges', 'bytes'), ('Cache-Control', 'no-cache'), ('X-Content-Type-Options', 'nosniff')]
        rng = self.headers.get('Range')
        if not rng and self.headers.get('If-None-Match') == etag:
            self.send_response(304)
            for k, v in common:
                self.send_header(k, v)
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        start, end, code = 0, size - 1, 200
        if rng and rng.startswith('bytes=') and ',' not in rng:
            a, _, b = rng[6:].strip().partition('-')
            try:
                if a == '':                       # 末尾から n バイト
                    start = max(0, size - int(b))
                else:
                    start = int(a)
                    end = min(int(b), size - 1) if b else size - 1
                if start > end or start >= size:
                    self.send_response(416)
                    self.send_header('Content-Range', f'bytes */{size}')
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return
                code = 206
            except ValueError:
                start, end, code = 0, size - 1, 200
        length = end - start + 1
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(length))
        if code == 206:
            self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        for k, v in common:
            self.send_header(k, v)
        self.end_headers()
        if head:
            return
        with open(fp, 'rb') as f:
            f.seek(start)
            left = length
            while left > 0:
                chunk = f.read(min(256 * 1024, left))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    return
                left -= len(chunk)


class DualStackServer(ThreadingHTTPServer):
    """IPv6 と IPv4 の両方で受ける（Tailscale の名前は両方の宛先を持つため）"""
    daemon_threads = True
    address_family = socket.AF_INET6

    def server_bind(self):
        try:
            self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        except OSError:
            pass
        super().server_bind()


class V4Server(ThreadingHTTPServer):
    daemon_threads = True


def main():
    ap = argparse.ArgumentParser(description='作品サイトのプレビュー（Tailscale の端末とこの PC からだけ見られる）')
    ap.add_argument('--port', type=int, default=8770)
    args = ap.parse_args()
    try:
        srv = DualStackServer(('::', args.port), Handler)
    except OSError:
        srv = V4Server(('0.0.0.0', args.port), Handler)
    print(f'preview: serving {ROOT} on port {args.port} (tailnet and this PC only)', flush=True)
    srv.serve_forever()


if __name__ == '__main__':
    main()
