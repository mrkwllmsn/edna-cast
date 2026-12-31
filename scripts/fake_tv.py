#!/usr/bin/python3
"""Stands in for the TV when testing linux/edna.py. Takes one call at a time, pairs with the code 123456, writes what
it is sent to OUT.h264 and OUT.pcm and prints a summary. Remembers computers until it exits.
usage: fake_tv.py OUT [--port N] [--calls N] [--mbit N, to act like bad Wi-Fi] [--impostor, to fail its own proof]"""
import argparse, base64, hashlib, hmac, json, secrets, socket, struct, time
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

p = argparse.ArgumentParser(); p.add_argument('out'); p.add_argument('--port', type=int, default=7979)
p.add_argument('--calls', type=int, default=1); p.add_argument('--mbit', type=float); p.add_argument('--impostor', action='store_true')
a = p.parse_args()
H = struct.Struct('>BqI'); CODE = '123456'; TV = 'f' * 32; keys = {}
mac = lambda key, *parts: hmac.new(key, '|'.join(parts).encode(), hashlib.sha256).hexdigest()


def admit(s, f, nonce):
    def read():
        kind, _, ln = H.unpack(f.read(H.size)); assert chr(kind) == 'U', chr(kind); return json.loads(f.read(ln))
    def say(**m):
        d = json.dumps(m).encode(); s.sendall(H.pack(ord('U'), 0, len(d)) + d)
    hi = read(); me, n = hi['id'], hi['nonce']; key = keys.get(me)
    if a.impostor: say(ok=True, mac='0' * 64); return 'fooled'
    if key and hi.get('mac') == mac(key, 'pc', TV, nonce, me, n):
        say(ok=True, mac=mac(key, 'tv', TV, nonce, me, n)); return 'remembered'
    mine = ec.generate_private_key(ec.SECP256R1())
    pub = base64.b64encode(mine.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)).decode()
    say(pair=True, pub=pub); theirs = read()['pub']
    talk = '|'.join((TV, nonce, me, n, pub, theirs))
    k = hashlib.sha256(mine.exchange(ec.ECDH(), serialization.load_der_public_key(base64.b64decode(theirs))) + talk.encode()).digest()
    for _ in range(3):
        if read()['proof'] == mac(k, 'pc', CODE, talk):
            keys[me] = bytes.fromhex(mac(k, 'remember', talk)); say(ok=True, mac=mac(k, 'tv', CODE, talk)); return 'paired'
        say(wrong=True)


def call(s):
    f = s.makefile('rb'); nonce = secrets.token_hex(16)
    s.sendall(json.dumps({'app': 'edna', 'v': 2, 'name': 'Fake TV', 'busy': False, 'id': TV, 'nonce': nonce}).encode() + b'\n')
    print('admit:', admit(s, f, nonce))
    limit = a.mbit and a.mbit * 1e6 / 8
    n = {}; size = {}; ages = []; last = None; back = 0; start = time.monotonic(); got = 0; end = 'hung up'
    with open(a.out + '.h264', 'wb') as v, open(a.out + '.pcm', 'wb') as w:
        while len(h := f.read(H.size)) == H.size:
            kind, pts, ln = H.unpack(h); d = f.read(ln); k = chr(kind); got += ln
            n[k] = n.get(k, 0) + 1; size[k] = size.get(k, 0) + ln
            if limit: time.sleep(max(0, got / limit - (time.monotonic() - start)))
            if k == 'C': print('config', d.decode())
            if k == 'P': s.sendall(H.pack(kind, pts, 0))
            if k == 'V':
                v.write(d); ages.append((time.monotonic_ns() // 1000 - pts) / 1000)
                back += last is not None and pts <= last; last = pts
            if k == 'A': w.write(d)
            if k == 'B': end = 'said bye'; break
    ages.sort()
    print('packets', n, 'bytes', size, end)
    if ages: print(f'capture to arrival: median {ages[len(ages)//2]:.1f} ms, worst {ages[-1]:.1f} ms; timestamps going backwards: {back}')


srv = socket.socket(); srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
if a.mbit: srv.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 65536)
srv.bind(('127.0.0.1', a.port)); srv.listen()
for _ in range(a.calls):
    try: call(srv.accept()[0])
    except (OSError, AssertionError, struct.error) as e: print('call ended:', repr(e))
