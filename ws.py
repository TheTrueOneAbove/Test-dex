"""Minimal server-side WebSocket (RFC 6455), standard library only."""
import base64
import hashlib
import socket
import struct
import threading

GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_IN = 1 << 20  # input messages are tiny; refuse anything near a megabyte


def accept_key(key):
    return base64.b64encode(hashlib.sha1(key.encode() + GUID).digest()).decode()


def frame(opcode, payload):
    n = len(payload)
    if n < 126:
        head = bytes([0x80 | opcode, n])
    elif n < 1 << 16:
        head = bytes([0x80 | opcode, 126]) + struct.pack(">H", n)
    else:
        head = bytes([0x80 | opcode, 127]) + struct.pack(">Q", n)
    return head + payload


def unmask(data, mask):
    """XOR with the 4-byte mask as one big integer: no per-byte Python loop (game mouse sends ~60+ msgs/s)."""
    n = len(data)
    key = int.from_bytes((mask * (n // 4 + 1))[:n], "little")
    return (int.from_bytes(data, "little") ^ key).to_bytes(n, "little")


class WebSocket:
    def __init__(self, sock, rfile):
        self.sock, self.rfile, self.lock, self.closed = sock, rfile, threading.Lock(), False
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)  # never hold back a small frame

    def send(self, data):
        """bytes -> binary frame, str -> text frame."""
        msg = frame(2, data) if isinstance(data, (bytes, bytearray)) else frame(1, data.encode())
        with self.lock:
            self.sock.sendall(msg)

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            with self.lock:
                self.sock.sendall(frame(8, b""))
            self.sock.shutdown(socket.SHUT_RDWR)  # unblocks a recv() waiting in another thread
        except OSError:
            pass

    def _read(self, n):
        data = self.rfile.read(n)
        if len(data) < n:
            raise EOFError
        return data

    def recv(self):
        """Next text/binary message as (opcode, bytes), or None once the peer closes. Answers pings."""
        buf, first = b"", 0
        try:
            while True:
                b0, b1 = self._read(2)
                op, n = b0 & 0x0F, b1 & 0x7F
                if n == 126:
                    n = struct.unpack(">H", self._read(2))[0]
                elif n == 127:
                    n = struct.unpack(">Q", self._read(8))[0]
                if n > MAX_IN:
                    return None
                mask = self._read(4) if b1 & 0x80 else None
                data = self._read(n)
                if mask:
                    data = unmask(data, mask)
                if op == 8:
                    return None
                if op == 9:
                    with self.lock:
                        self.sock.sendall(frame(10, data))
                elif op != 10:
                    if op:
                        first = op
                    buf += data
                    if b0 & 0x80:
                        return first, buf
        except (EOFError, OSError, ValueError):
            return None
