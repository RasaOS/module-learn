"""Signing for the broker: Ed25519 (RFC 8032) and HMAC-SHA256.

Ed25519 here is the RFC 8032 §6 reference algorithm in pure Python, so the
learner needs nothing outside the standard library, and `check-brain` can
verify a brain offline with only the broker's public key.

It is NOT constant-time. That is acceptable for this use: the broker signs
its own state seals on the human's machine; the threat model (PLAN §2) is a
model that cannot read the key file, not a co-resident timing attacker.
"""

import hashlib
import hmac
import os

from .util import LearnError, atomic_write

_p = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493
_d = -121665 * pow(121666, _p - 2, _p) % _p
_SQRT_M1 = pow(2, (_p - 1) // 4, _p)


def _sha512(data):
    return hashlib.sha512(data).digest()


def _sha512_modq(data):
    return int.from_bytes(_sha512(data), "little") % _L


def _point_add(P, Q):
    A = (P[1] - P[0]) * (Q[1] - Q[0]) % _p
    B = (P[1] + P[0]) * (Q[1] + Q[0]) % _p
    C = 2 * P[3] * Q[3] * _d % _p
    D = 2 * P[2] * Q[2] % _p
    E, F, G, H = B - A, D - C, D + C, B + A
    return (E * F % _p, G * H % _p, F * G % _p, E * H % _p)


def _point_mul(s, P):
    Q = (0, 1, 1, 0)
    while s > 0:
        if s & 1:
            Q = _point_add(Q, P)
        P = _point_add(P, P)
        s >>= 1
    return Q


def _point_equal(P, Q):
    if (P[0] * Q[2] - Q[0] * P[2]) % _p != 0:
        return False
    if (P[1] * Q[2] - Q[1] * P[2]) % _p != 0:
        return False
    return True


def _recover_x(y, sign):
    if y >= _p:
        return None
    x2 = (y * y - 1) * pow(_d * y * y + 1, _p - 2, _p)
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (_p + 3) // 8, _p)
    if (x * x - x2) % _p != 0:
        x = x * _SQRT_M1 % _p
    if (x * x - x2) % _p != 0:
        return None
    if (x & 1) != sign:
        x = _p - x
    return x


_g_y = 4 * pow(5, _p - 2, _p) % _p
_g_x = _recover_x(_g_y, 0)
_G = (_g_x, _g_y, 1, _g_x * _g_y % _p)


def _compress(P):
    zinv = pow(P[2], _p - 2, _p)
    x = P[0] * zinv % _p
    y = P[1] * zinv % _p
    return int.to_bytes(y | ((x & 1) << 255), 32, "little")


def _decompress(s):
    if len(s) != 32:
        return None
    y = int.from_bytes(s, "little")
    sign = y >> 255
    y &= (1 << 255) - 1
    x = _recover_x(y, sign)
    if x is None:
        return None
    return (x, y, 1, x * y % _p)


def _expand(secret):
    if len(secret) != 32:
        raise ValueError("Ed25519 secret must be 32 bytes")
    h = _sha512(secret)
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    return a, h[32:]


def public_key(secret):
    a, _ = _expand(secret)
    return _compress(_point_mul(a, _G))


def sign(secret, message):
    a, prefix = _expand(secret)
    A = _compress(_point_mul(a, _G))
    r = _sha512_modq(prefix + message)
    Rs = _compress(_point_mul(r, _G))
    h = _sha512_modq(Rs + A + message)
    s = (r + h * a) % _L
    return Rs + int.to_bytes(s, 32, "little")


def verify(public, message, signature):
    if len(public) != 32 or len(signature) != 64:
        return False
    A = _decompress(public)
    if A is None:
        return False
    Rs = signature[:32]
    R = _decompress(Rs)
    if R is None:
        return False
    s = int.from_bytes(signature[32:], "little")
    if s >= _L:
        return False
    h = _sha512_modq(Rs + public + message)
    return _point_equal(_point_mul(s, _G), _point_add(R, _point_mul(h, A)))


PUBKEY_PREFIX = "rasa-learn-ed25519 "


def format_public(pub):
    return PUBKEY_PREFIX + pub.hex() + "\n"


def parse_public(text):
    text = text.strip()
    if not text.startswith(PUBKEY_PREFIX.strip()):
        raise LearnError("bad_pubkey", "not a rasa-learn public key")
    return bytes.fromhex(text.split()[1])


class Keys:
    """The broker's private key material, kept in the broker's state dir (0700)."""

    def __init__(self, state_dir):
        self.dir = os.path.join(state_dir, "keys")
        os.makedirs(self.dir, mode=0o700, exist_ok=True)
        os.chmod(self.dir, 0o700)
        self._seed = self._load_or_create("ed25519.seed", 32)
        self._hmac = self._load_or_create("hmac.key", 32)
        self.public = public_key(self._seed)

    def _load_or_create(self, name, n):
        path = os.path.join(self.dir, name)
        if os.path.exists(path):
            with open(path, "rb") as f:
                data = f.read()
            if len(data) != n:
                raise LearnError("bad_key", "key file has the wrong length: " + name)
            return data
        data = os.urandom(n)
        atomic_write(path, data, mode=0o600)
        return data

    def sign(self, message):
        return sign(self._seed, message)

    def mac(self, data):
        if isinstance(data, str):
            data = data.encode("utf-8")
        return hmac.new(self._hmac, data, hashlib.sha256).hexdigest()

    def check_mac(self, data, mac):
        return hmac.compare_digest(self.mac(data), mac or "")
