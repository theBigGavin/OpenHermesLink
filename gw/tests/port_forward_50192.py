#!/usr/bin/env python3
"""Tiny TCP forwarder: host:50192 -> 127.0.0.1:50191 (the VPS gateway's direct listener).

Used only to verify the app's direct path from inside the Android emulator, which cannot route
the Tailscale 100.64/10 range: the emulator reaches its host as 10.0.2.2, and this forwarder
bridges that to the real direct endpoint.
"""
import socket
import threading

LISTEN = ("0.0.0.0", 50192)
TARGET = ("127.0.0.1", 50191)


def pipe(src, dst):
    try:
        while True:
            data = src.recv(65536)
            if not data:
                break
            dst.sendall(data)
    except Exception:
        pass
    finally:
        for s in (src, dst):
            try:
                s.close()
            except Exception:
                pass


def main():
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(LISTEN)
    srv.listen(16)
    while True:
        conn, _ = srv.accept()
        try:
            upstream = socket.create_connection(TARGET, timeout=10)
        except Exception:
            conn.close()
            continue
        threading.Thread(target=pipe, args=(conn, upstream), daemon=True).start()
        threading.Thread(target=pipe, args=(upstream, conn), daemon=True).start()


if __name__ == "__main__":
    main()
