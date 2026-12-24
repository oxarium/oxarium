#!/usr/bin/env python3
"""The runner's DNS while a server gets a domain (real.sh, the word `move`).

  names.py DOMAIN=ADDRESS...
        answers every name in or below a DOMAIN with its ADDRESS, as three records of type A do whose names
        begin with a star, and asks the runner's own resolver for all the others. It listens on 127.0.0.55,
        which real.sh makes the runner's resolver: QEMU hands the machine's questions to that one.
"""
import socket
import struct
import sys
import threading

LISTEN, RESOLVER = ("127.0.0.55", 53), ("127.0.0.53", 53)


def question(query):
    """A query's name and type, and where its question ends."""
    labels, at = [], 12
    while query[at]:
        labels.append(query[at + 1 : at + 1 + query[at]].decode("ascii", "replace").lower())
        at += query[at] + 1
    return ".".join(labels), struct.unpack(">H", query[at + 1 : at + 3])[0], at + 5


def answer(query, domains):
    name, kind, end = question(query)
    address = next((a for domain, a in domains.items() if name == domain or name.endswith("." + domain)), None)
    if address is None:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(5)
            s.sendto(query, RESOLVER)
            return s.recv(4096)
    record = b"\xc0\x0c" + struct.pack(">HHIH", 1, 1, 5, 4) + socket.inet_aton(address) if kind == 1 else b""
    return query[:2] + struct.pack(">5H", 0x8580, 1, 1 if record else 0, 0, 0) + query[12:end] + record


def main():
    domains = dict(word.split("=", 1) for word in sys.argv[1:])
    if not domains:
        sys.exit(__doc__)
    server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    server.bind(LISTEN)

    def serve(query, asker):
        try:
            server.sendto(answer(query, domains), asker)
        except TimeoutError:   # the runner's resolver knows no such name and says nothing: whoever asked asks again
            pass
        except (OSError, IndexError, struct.error) as error:
            print(f"{asker}: {error}", file=sys.stderr, flush=True)

    while True:
        threading.Thread(target=serve, args=server.recvfrom(4096), daemon=True).start()


if __name__ == "__main__":
    main()
