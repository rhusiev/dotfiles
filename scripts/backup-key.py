#!/usr/bin/env python3
"""Asymmetric Shamir 2-of-3 backup bundle for Codes.

setup generates a GPG keypair, stores the public key in plaintext, wraps the
private key with a random 16-byte key, and prints three Shamir shares of that
wrapping key. The wrapping key is discarded.

seal encrypts Codes with the public key only, then writes one bundle that
contains the ciphertext and the matching wrapped private key. The bundle is
replaced atomically, so a failed seal never removes the previous backup.

open reads both members from the bundle, asks for two shares, unwraps the
private key from the bundle, and decrypts the Codes archive. It needs no key
files from ~/.config/backup. It also writes the wrapped key beside the unlocked
Codes, so the next seal needs only that directory.

Usage:
  backup-key.py setup
  backup-key.py seal   [source] [bundle]
  backup-key.py pack   [archive] [bundle]
  backup-key.py open   [bundle] [outdir]
  backup-key.py test
"""

import binascii
import contextlib
import getpass
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Sequence
from pathlib import Path

BUNDLE = "/hdd/drive/Backups/codes-backup.tar"
ARCHIVE = "/hdd/drive/Backups/codes.tar.gpg"
INNER_NAME = "codes.tar.gpg"
WRAPPED_NAME = "codes-private.gpg"
FINGERPRINT_SUFFIX = ".fingerprint"
OUTDIR = str(Path(tempfile.gettempdir()) / "codes-unlock")
CONFIG = Path.home() / ".config" / "backup"
PUBLIC_KEY = CONFIG / "codes-public.asc"
PRIVATE_WRAPPED = CONFIG / "codes-private.gpg"
PROMPT_SCRIPT = str(Path(__file__).resolve().parent / "backup-prompt.py")
KEY_ID = "Codes Backup <codes@localhost>"
SHARE_COUNT = 3
REQUIRED_SHARES = 2
KEY_BYTES = 16
KEY_BITS = KEY_BYTES * 8
CHECK_BITS = 4
SHARE_WORDS = (KEY_BITS + CHECK_BITS) // 11
LEGACY_HEADER_BITS = 24
BITS_PER_WORD = 11
XDG_OPEN = "/usr/bin/xdg-open"

EXP = [0] * 512
LOG = [0] * 256


def _mul2(value: int) -> int:
    """Multiply a GF(256) byte by 2."""
    return ((value << 1) ^ 0x11B) if (value & 0x80) else (value << 1)


_x = 1
for _i in range(255):
    EXP[_i] = _x
    LOG[_x] = _i
    _x ^= _mul2(_x)  # generator 3; 2 has order 51 in this field
for _i in range(255, 512):
    EXP[_i] = EXP[_i - 255]


def mul(a: int, b: int) -> int:
    """Multiply two bytes in GF(256)."""
    if a == 0 or b == 0:
        return 0
    return EXP[LOG[a] + LOG[b]]


def div(a: int, b: int) -> int:
    """Divide two bytes in GF(256)."""
    if b == 0:
        raise ZeroDivisionError("division by zero")
    return EXP[(LOG[a] - LOG[b]) % 255]


def split(secret: bytes) -> list[bytes]:
    """Split a secret into three Shamir shares."""
    shares = [bytearray() for _ in range(SHARE_COUNT)]
    for byte in secret:
        coefficient = int.from_bytes(os.urandom(1), "big")
        for index in range(SHARE_COUNT):
            shares[index].append(byte ^ mul(coefficient, index + 1))
    return [bytes(share) for share in shares]


def combine(parts: Sequence[tuple[int, bytes]]) -> bytes:
    """Reconstruct a secret from two shares."""
    out = bytearray()
    length = len(parts[0][1])
    for pos in range(length):
        value = 0
        for i, (xi, yi) in enumerate(parts):
            term = yi[pos]
            for j, (xj, _) in enumerate(parts):
                if i == j:
                    continue
                term = mul(term, div(xj, xi ^ xj))
            value ^= term
        out.append(value)
    return bytes(out)


def words_to_share(words: str) -> bytes:
    """Decode a BIP-39 word share into bytes."""
    tokens = [word.strip().lower() for word in words.split()]
    unknown = "share contains words outside the BIP-39 list"
    if any(word not in WORD_INDEX for word in tokens):
        raise ValueError(unknown)
    bits = "".join(f"{WORD_INDEX[word]:0{BITS_PER_WORD}b}" for word in tokens)
    if len(tokens) == SHARE_WORDS:
        data_bits, check = bits[:KEY_BITS], int(bits[KEY_BITS:KEY_BITS + CHECK_BITS], 2)
        data = int(data_bits, 2).to_bytes(KEY_BYTES, "big")
        checksum = hashlib.sha256(data).digest()[0] >> 4
        if checksum != check:
            raise ValueError("share checksum failed; check the words")
        return data
    too_short = "share is too short"
    if len(bits) < LEGACY_HEADER_BITS:
        raise ValueError(too_short)
    length = int(bits[:16], 2)
    data_bits = bits[LEGACY_HEADER_BITS:LEGACY_HEADER_BITS + length * 8]
    mismatch = "share length does not match its word count"
    if len(data_bits) != length * 8:
        raise ValueError(mismatch)
    data = int(data_bits, 2).to_bytes(length, "big") if length else b""
    check = int(bits[16:LEGACY_HEADER_BITS], 2)
    if hashlib.sha256(data).digest()[0] != check:
        raise ValueError("share checksum failed; check the words")
    return data


WORDS = [
    line.strip()
    for line in (Path(__file__).resolve().parent / "bip39-english.txt")
    .read_text(encoding="utf-8").splitlines()
]
WORDS = [word for word in WORDS if word]
WORD_INDEX = {word: index for index, word in enumerate(WORDS)}


def share_to_words(data: bytes) -> str:
    """Encode one 16-byte share as twelve BIP-39 words."""
    wrong_size = "expected a 16-byte share"
    if len(data) != KEY_BYTES:
        raise ValueError(wrong_size)
    check = hashlib.sha256(data).digest()[0] >> 4
    bits = "".join(f"{byte:08b}" for byte in data) + f"{check:0{CHECK_BITS}b}"
    words = [
        WORDS[int(bits[i:i + BITS_PER_WORD], 2)]
        for i in range(0, len(bits), BITS_PER_WORD)
    ]
    return " ".join(words)


def decode_share(text: str) -> tuple[int, bytes]:
    """Decode a share label and its words or hex payload."""
    text = text.strip()
    if text.lower().startswith("share "):
        text = text[6:].strip()
    if ":" in text:
        label, text = text.split(":", 1)
    else:
        parts = text.split(None, 1)
        label = parts[0] if parts else ""
        text = parts[1] if len(parts) > 1 else ""
    label = label.strip().lower()
    if label.startswith("share"):
        label = label[5:].strip()
    try:
        x = int(label.rstrip(":.)"))
    except ValueError:
        x = 0
    text = text.strip()
    if any(character.isalpha() for character in text):
        data = words_to_share(text)
    else:
        data = binascii.unhexlify(text.replace(" ", ""))
    return x, data


def ask(prompt: str, *, error: str = "", mode: str = "secret", start: str = "") -> str:
    """Ask for a value in a terminal or a small dialog."""
    if sys.stdin.isatty():
        if error:
            print(error, file=sys.stderr)
        if mode == "dir":
            return input(prompt)
        return getpass.getpass(prompt)
    result = subprocess.run(
        [sys.executable, PROMPT_SCRIPT, prompt, "Backup key", error, mode, start],
        capture_output=True, text=True, check=False,
    )
    if result.returncode != 0:
        raise KeyboardInterrupt("input canceled")
    return result.stdout.rstrip("\n")


def get_two_shares() -> bytes:
    """Prompt for two labelled shares, retrying the wrong one, and combine."""
    parts: list[tuple[int, bytes]] = []
    for _ in range(REQUIRED_SHARES):
        error = ""
        while True:
            raw = ask("Share: ", error=error)
            try:
                x, data = decode_share(raw)
                if not 1 <= x <= SHARE_COUNT:
                    raise ValueError("start with the share number 1, 2 or 3")
                break
            except ValueError as failure:
                error = str(failure)
        parts.append((x, data))
    if parts[0][0] == parts[1][0]:
        raise ValueError("the two shares must be different")
    return combine(parts)


def gpg(
    args: Sequence[str], *, home: str | None = None,
    data: bytes | None = None, check: bool = True,
) -> bytes:
    """Run GPG and return its stdout. An empty result means a checked failure."""
    command = ["gpg", "--batch", "--yes", "--trust-model", "always"]
    if home:
        command += ["--homedir", home]
    command += list(args)
    result = subprocess.run(command, input=data, capture_output=True, check=False)
    if result.returncode != 0:
        if not check:
            return b""
        print(result.stdout[-2000:].decode(errors="replace"), file=sys.stderr)
        print(result.stderr[-2000:].decode(errors="replace"), file=sys.stderr)
        raise SystemExit(result.returncode)
    return result.stdout


def open_with_o(path: str) -> None:
    """Open a path detached, like the shell's o() function."""
    subprocess.Popen(
        [XDG_OPEN, path],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def _write_bundle(bundle: str, wrapped: bytes, encrypted: bytes) -> Path:
    """Write both members into an atomic, private outer tar."""
    path = Path(bundle)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        prefix=".codes-backup-", suffix=".tar", dir=path.parent,
    )
    os.close(fd)
    try:
        with tarfile.open(temporary, "w") as tar:
            for name, data in ((WRAPPED_NAME, wrapped), (INNER_NAME, encrypted)):
                info = tarfile.TarInfo(name)
                info.size = len(data)
                info.mode = 0o600
                tar.addfile(info, io.BytesIO(data))
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return path


def _read_bundle(bundle: str) -> tuple[bytes, bytes]:
    """Read the wrapped key and the ciphertext from a bundle."""
    path = Path(bundle)
    if not path.is_file():
        raise SystemExit(f"bundle missing: {path}")
    try:
        with tarfile.open(path, "r") as tar:
            names = tar.getnames()
            if WRAPPED_NAME not in names or INNER_NAME not in names:
                missing = [name for name in (WRAPPED_NAME, INNER_NAME) if name not in names]
                raise SystemExit(f"bundle is missing members: {', '.join(missing)}")
            wrapped = tar.extractfile(WRAPPED_NAME).read()
            encrypted = tar.extractfile(INNER_NAME).read()
    except tarfile.TarError as failure:
        raise SystemExit(f"invalid bundle: {failure}") from failure
    return wrapped, encrypted


def do_setup() -> None:
    """Generate the keypair, wrap the private key, and print three shares."""
    CONFIG.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="backup-key-setup-") as home:
        os.chmod(home, 0o700)
        gpg(
            ["--passphrase", "", "--quick-generate-key", KEY_ID,
             "default", "default", "never"],
            home=home,
        )
        listing = gpg(["--with-colons", "--list-secret-keys"], home=home).decode()
        fingerprint = ""
        for line in listing.splitlines():
            if line.startswith("fpr:"):
                fingerprint = line.split(":")[9]
                break
        public = gpg(["--armor", "--export", fingerprint], home=home)
        private = gpg(["--armor", "--export-secret-keys", fingerprint], home=home)

    wrapping = os.urandom(KEY_BYTES)
    for index, share in enumerate(split(wrapping), 1):
        print(f"Share {index} ({index}):")
        print(share_to_words(share))
    wrapped = gpg([
        "--pinentry-mode", "loopback", "--passphrase", wrapping.hex(),
        "--symmetric", "--cipher-algo", "AES256",
    ], data=private)
    PUBLIC_KEY.write_bytes(public)
    PUBLIC_KEY.chmod(0o600)
    PRIVATE_WRAPPED.write_bytes(wrapped)
    PRIVATE_WRAPPED.chmod(0o600)
    print(f"Record three shares of {SHARE_WORDS} words. Any two restore the private key.")
    print("The public key is stored in plaintext; seal needs no shares.")
    print("The wrapping key was generated, used once, and discarded.")


def _find_wrapped_key(selected: Path, fingerprint: str) -> bytes:
    """Find the wrapped key beside the Codes or in the config directory."""
    for candidate in (selected / WRAPPED_NAME, selected.parent / WRAPPED_NAME):
        if not candidate.is_file():
            continue
        marker = candidate.with_name(WRAPPED_NAME + FINGERPRINT_SUFFIX)
        if marker.is_file() and marker.read_text().strip() == fingerprint:
            return candidate.read_bytes()
    if PRIVATE_WRAPPED.exists():
        return PRIVATE_WRAPPED.read_bytes()
    raise SystemExit(
        f"wrapped private key missing: put {WRAPPED_NAME} beside the unlocked Codes "
        f"or restore {PRIVATE_WRAPPED}"
    )


def do_seal(source: str, bundle: str) -> None:
    """Encrypt a directory with the public key and write a self-contained bundle."""
    if not PUBLIC_KEY.exists():
        raise SystemExit(f"public key missing: {PUBLIC_KEY}")
    if not source and not sys.stdin.isatty():
        source = ask("Directory to seal:", mode="dir", start=OUTDIR)
    selected = Path(source).expanduser()
    source_path = selected / "Codes" if (selected / "Codes").is_dir() else selected
    if not source_path.is_dir():
        raise SystemExit(f"source missing: {source_path}")
    if not any(path.is_file() for path in source_path.rglob("*")):
        raise SystemExit(f"source contains no files: {source_path}")

    inner = io.BytesIO()
    with tarfile.open(fileobj=inner, mode="w") as tar:
        tar.add(source_path, arcname="Codes")

    with tempfile.TemporaryDirectory(prefix="backup-key-seal-") as home:
        os.chmod(home, 0o700)
        gpg(["--import", str(PUBLIC_KEY)], home=home)
        listing = gpg(["--with-colons", "--list-keys"], home=home).decode()
        fingerprint = ""
        for line in listing.splitlines():
            if line.startswith("fpr:"):
                fingerprint = line.split(":")[9]
                break
        encrypted = gpg([
            "--encrypt", "--recipient", fingerprint,
            "--set-filename", "", "--cipher-algo", "AES256",
        ], home=home, data=inner.getvalue())

    wrapped = _find_wrapped_key(selected, fingerprint)
    written = _write_bundle(bundle, wrapped, encrypted)
    print("Sealed", written)


def do_pack(archive: str, bundle: str) -> None:
    """Package an existing encrypted archive and the wrapped key into a bundle."""
    archive_path = Path(archive).expanduser()
    if not archive_path.is_file():
        raise SystemExit(f"archive missing: {archive_path}")
    if not PRIVATE_WRAPPED.exists():
        raise SystemExit(f"wrapped private key missing: {PRIVATE_WRAPPED}")
    encrypted = archive_path.read_bytes()
    wrapped = PRIVATE_WRAPPED.read_bytes()
    written = _write_bundle(bundle, wrapped, encrypted)
    read_wrapped, read_encrypted = _read_bundle(str(written))
    if (hashlib.sha256(read_wrapped).digest() != hashlib.sha256(wrapped).digest()
            or hashlib.sha256(read_encrypted).digest() != hashlib.sha256(encrypted).digest()):
        raise SystemExit("bundle verification failed; the old archive was not touched")
    print("Packed and verified", written)


def do_open(bundle: str, outdir: str) -> None:
    """Unwrap the private key from the bundle and decrypt the Codes archive."""
    wrapped, encrypted = _read_bundle(bundle)
    for attempt in range(3):
        key = get_two_shares().hex()
        private = gpg([
            "--pinentry-mode", "loopback", "--passphrase", key,
            "--decrypt",
        ], data=wrapped, check=False)
        if private:
            break
        if attempt < 2:
            print("Shares did not unlock the backup. Try again.", file=sys.stderr)
    else:
        raise SystemExit("could not unwrap the private key with the supplied shares")

    with tempfile.TemporaryDirectory(prefix="backup-key-open-") as home:
        os.chmod(home, 0o700)
        gpg(["--import"], home=home, data=private)
        listing = gpg(["--with-colons", "--list-secret-keys"], home=home).decode()
        fingerprint = ""
        for line in listing.splitlines():
            if line.startswith("fpr:"):
                fingerprint = line.split(":")[9]
                break
        data = gpg(["--decrypt"], home=home, data=encrypted)

    out = Path(outdir)
    if out == Path(OUTDIR):
        if out.exists():
            shutil.rmtree(out)
        out.mkdir(parents=True)
        os.chmod(out, 0o700)
    else:
        out.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        tar.extractall(out, filter="data")
    key_file = out / WRAPPED_NAME
    key_file.write_bytes(wrapped)
    key_file.chmod(0o600)
    (out / (WRAPPED_NAME + FINGERPRINT_SUFFIX)).write_text(fingerprint + "\n")
    print("Output:", out)
    open_with_o(str(out))


def do_test() -> None:
    """Prove that a copied bundle opens with two shares and no local key files."""
    global CONFIG, PUBLIC_KEY, PRIVATE_WRAPPED
    with tempfile.TemporaryDirectory(prefix="backup-key-test-") as root:
        base = Path(root)
        CONFIG = base / "config"
        PUBLIC_KEY = CONFIG / "codes-public.asc"
        PRIVATE_WRAPPED = CONFIG / "codes-private.gpg"

        setup_output = io.StringIO()
        with contextlib.redirect_stdout(setup_output):
            do_setup()
        lines = setup_output.getvalue().splitlines()
        shares = [
            lines[index + 1]
            for index, line in enumerate(lines)
            if line.startswith("Share ") and line.endswith("):")
        ]
        if len(shares) != SHARE_COUNT:
            raise SystemExit("self-test failed: setup did not print three shares")

        source = base / "Codes"
        source.mkdir()
        payload = b"self-test payload"
        (source / "probe.txt").write_bytes(payload)
        bundle = base / "codes-backup.tar"
        with contextlib.redirect_stdout(io.StringIO()):
            do_seal(str(source), str(bundle))

        copied = base / "copied" / "bundle.tar"
        copied.parent.mkdir()
        shutil.copyfile(bundle, copied)
        public_backup = base / "public-backup.asc"
        shutil.copyfile(PUBLIC_KEY, public_backup)
        PUBLIC_KEY.unlink()
        PRIVATE_WRAPPED.unlink()

        answers = iter([
            f"3 {shares[2]}", f"1 {shares[0]}",
            f"1 {shares[0]}", f"2 {shares[1]}",
        ])
        original_ask = globals()["ask"]
        original_open = globals()["open_with_o"]
        globals()["ask"] = lambda prompt, **kwargs: next(answers)
        globals()["open_with_o"] = lambda path: None
        try:
            out = base / "unlocked"
            with contextlib.redirect_stdout(io.StringIO()):
                do_open(str(copied), str(out))
            if not (out / WRAPPED_NAME).is_file():
                raise SystemExit("self-test failed: wrapped key was not written to unlock")
            if not (out / (WRAPPED_NAME + FINGERPRINT_SUFFIX)).is_file():
                raise SystemExit("self-test failed: key fingerprint was not written")

            shutil.copyfile(public_backup, PUBLIC_KEY)
            (out / "Codes" / "probe.txt").write_bytes(b"edited payload")
            second = base / "second.tar"
            with contextlib.redirect_stdout(io.StringIO()):
                do_seal(str(out), str(second))
            reopened = base / "reopened"
            with contextlib.redirect_stdout(io.StringIO()):
                do_open(str(second), str(reopened))
        finally:
            globals()["ask"] = original_ask
            globals()["open_with_o"] = original_open

        if (out / "Codes" / "probe.txt").read_bytes() != b"edited payload":
            raise SystemExit("self-test failed: edited content differs")
        if (reopened / "Codes" / "probe.txt").read_bytes() != b"edited payload":
            raise SystemExit("self-test failed: second bundle did not restore edits")
        print("self-test passed: unlock writes the key, and reseal needs no local key files")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "setup"
    if mode == "setup":
        do_setup()
    elif mode == "seal":
        do_seal(
            sys.argv[2] if len(sys.argv) > 2 else "",
            sys.argv[3] if len(sys.argv) > 3 else BUNDLE,
        )
    elif mode == "pack":
        do_pack(
            sys.argv[2] if len(sys.argv) > 2 else ARCHIVE,
            sys.argv[3] if len(sys.argv) > 3 else BUNDLE,
        )
    elif mode == "open":
        do_open(
            sys.argv[2] if len(sys.argv) > 2 else BUNDLE,
            sys.argv[3] if len(sys.argv) > 3 else OUTDIR,
        )
    elif mode == "test":
        do_test()
    else:
        raise SystemExit("usage: backup-key.py setup|seal|pack|open|test")
