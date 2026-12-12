#!/usr/bin/python3 -I
# Relay the real adapter to a virtual one and correct the handle in
# Read Encryption Key Size replies (RTL8822BE firmware answers handle 1
# even when the command addressed handle 2; see the ds4-bluetooth guide).
# Started by ds4-play, which owns its lifecycle. Assumes each read on the
# HCI user channel and /dev/vhci returns exactly one HCI packet, as in the
# manual trials that proved this logic on 2026-12-12.
import os, select, socket, struct

READ_KEY_SIZE = b"\x08\x14"
# Handle of the one outstanding key-size read. The kernel issues these one
# at a time, and keeping only the latest means a lost reply cannot shift
# later corrections onto earlier handles.
pending = None

def from_host(p):
    global pending
    if p[:1] == b"\x01":
        if len(p) >= 6 and p[1:3] == READ_KEY_SIZE:
            pending = p[4:6]
        elif len(p) >= 3 and p[1:3] == b"\x03\x0c":  # HCI Reset
            pending = None
    return p

def from_adapter(p):
    global pending
    if p[:2] == b"\x04\x0e" and p[4:6] == READ_KEY_SIZE and pending is not None:
        want = pending
        pending = None
        # Rewrite failed replies too, or the error lands on the first link.
        if len(p) >= 9 and p[7:9] != want:
            print("fixed handle", struct.unpack("<H", p[7:9])[0],
                  "->", struct.unpack("<H", want)[0], flush=True)
            p = p[:7] + want + p[9:]
    return p

def relay(adapter, virtual):
    while True:
        for fd in select.select([adapter, virtual], [], [])[0]:
            p = os.read(fd, 4096)
            if not p:
                return
            if fd == adapter:
                os.write(virtual, from_adapter(p))
            elif p[0] == 0xFF:
                print("virtual adapter: index", p[2] | p[3] << 8, flush=True)
            else:
                os.write(adapter, from_host(p))

def main():
    s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_RAW, socket.BTPROTO_HCI)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
    s.bind((0, socket.HCI_CHANNEL_USER))
    v = os.open("/dev/vhci", os.O_RDWR)
    os.write(v, b"\xff\x00")
    try:
        relay(s.fileno(), v)
    except KeyboardInterrupt:
        pass

if __name__ == "__main__":
    main()
