"""Minimal fscrypt v2 ioctls (Linux, root) for tests: add/remove a key, set a policy."""
import fcntl, os, struct

def _iowr(nr, size, rw=3):
    return (rw << 30) | (size << 16) | (ord("f") << 8) | nr

SET_POLICY = _iowr(19, 12, rw=2)      # _IOR('f', 19, struct fscrypt_policy_v1)
ADD_KEY = _iowr(23, 80)
REMOVE_KEY = _iowr(24, 64)
SPEC_IDENTIFIER = 2


def add_key(mnt, raw):
    """Add a 64-byte master key to the filesystem; returns its 16-byte identifier."""
    arg = bytearray(struct.pack("=II32sII32s", SPEC_IDENTIFIER, 0, b"", len(raw), 0, b"") + raw)
    fd = os.open(mnt, os.O_RDONLY)
    try:
        fcntl.ioctl(fd, ADD_KEY, arg)
    finally:
        os.close(fd)
    return bytes(arg[8:24])


def remove_key(mnt, ident):
    arg = bytearray(struct.pack("=II32sI20s", SPEC_IDENTIFIER, 0, ident, 0, b""))
    fd = os.open(mnt, os.O_RDONLY)
    try:
        fcntl.ioctl(fd, REMOVE_KEY, arg)
    finally:
        os.close(fd)


def set_policy(d, ident):
    """Encrypt empty directory d (AES-256-XTS / AES-256-CTS, v2)."""
    pol = struct.pack("=BBBB4s16s", 2, 1, 4, 2, b"", ident)  # flags 2 = PAD_16
    fd = os.open(d, os.O_RDONLY)
    try:
        fcntl.ioctl(fd, SET_POLICY, pol)
    finally:
        os.close(fd)
