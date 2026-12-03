#!/usr/bin/env python3
"""Shamir 2-of-3 backup bundle for Codes, encrypted with post-quantum age.

setup generates a random 16-byte secret and prints three Shamir shares of it.
The secret derives an age ML-KEM-768 + X25519 identity. Only the matching
recipient (public key) is stored; the secret and the identity are discarded.

seal encrypts Codes to the recipient, then writes one bundle that holds the
ciphertext and the recipient. The bundle is replaced atomically, so a failed
seal never removes the previous backup.

open asks for two shares, derives the identity in memory, checks it against
the bundle's recipient and decrypts. It needs no key files from
~/.config/backup. It also writes the recipient beside the unlocked Codes, so
the next seal needs only that directory.

Usage:
  key.py setup
  key.py seal   [source] [bundle]
  key.py open   [bundle] [outdir]
  key.py test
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
INNER_NAME = "codes.tar.age"
RECIPIENT_NAME = "codes-recipient.txt"
OUTDIR = str(Path(tempfile.gettempdir()) / "codes-unlock")
# Public keys live beside the backups, so Nextcloud brings them to a new machine
CONFIG = Path("/hdd/drive/Backups/backup-config")
RECIPIENT = CONFIG / RECIPIENT_NAME
PROMPT_SCRIPT = str(Path(__file__).resolve().parent / "prompt.py")
AGE = os.environ.get("AGE", "/usr/bin/age")
AGE_KEYGEN = os.environ.get("AGE_KEYGEN", "/usr/bin/age-keygen")
# age encodes a hybrid post-quantum identity as Bech32 of a 32-byte seed
IDENTITY_HRP = "age-secret-key-pq-"
# Domain separation for the seed derived from the Shamir secret
SEED_CONTEXT = b"codes-backup age-pq seed v1"
SHARE_COUNT = 3
REQUIRED_SHARES = 2
OPEN_ATTEMPTS = 3
KEY_BYTES = 16
KEY_BITS = KEY_BYTES * 8
CHECK_BITS = 4
SHARE_WORDS = (KEY_BITS + CHECK_BITS) // 11
LEGACY_HEADER_BITS = 24
BITS_PER_WORD = 11
XDG_OPEN = "/usr/bin/xdg-open"

BECH32_CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
BECH32_GENERATOR = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
BECH32_CHECKSUM_LENGTH = 6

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


def _bech32_polymod(values: Sequence[int]) -> int:
    check = 1
    for value in values:
        top = check >> 25
        check = (check & 0x1FFFFFF) << 5 ^ value
        for index, generator in enumerate(BECH32_GENERATOR):
            if (top >> index) & 1:
                check ^= generator
    return check


def _bech32_encode(hrp: str, data: bytes) -> str:
    """Encode bytes as Bech32, without the BIP-173 90-character limit."""
    bits = "".join(f"{byte:08b}" for byte in data)
    bits += "0" * (-len(bits) % 5)
    groups = [int(bits[i:i + 5], 2) for i in range(0, len(bits), 5)]
    expanded = [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp]
    polymod = _bech32_polymod(expanded + groups + [0] * BECH32_CHECKSUM_LENGTH) ^ 1
    checksum = [
        (polymod >> 5 * (BECH32_CHECKSUM_LENGTH - 1 - i)) & 31
        for i in range(BECH32_CHECKSUM_LENGTH)
    ]
    return hrp + "1" + "".join(BECH32_CHARSET[g] for g in groups + checksum)


def derive_identity(secret: bytes) -> str:
    """Derive the age post-quantum identity from the Shamir secret."""
    seed = hashlib.sha256(SEED_CONTEXT + secret).digest()
    return _bech32_encode(IDENTITY_HRP, seed).upper()


def run_tool(command: Sequence[str], data: bytes | None = None) -> bytes:
    """Run an age tool and return stdout. Its stderr never holds a secret."""
    result = subprocess.run(list(command), input=data, capture_output=True, check=False)
    if result.returncode != 0:
        print(result.stderr[-2000:].decode(errors="replace"), file=sys.stderr)
        raise SystemExit(result.returncode)
    return result.stdout


def recipient_of(identity: str) -> str:
    """Return the recipient for an identity, without writing it to disk."""
    return run_tool([AGE_KEYGEN, "-y"], data=identity.encode()).decode().strip()


def open_with_o(path: str) -> None:
    """Open a path detached, like the shell's o() function."""
    subprocess.Popen(
        [XDG_OPEN, path],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def _write_bundle(bundle: str, recipient: bytes, encrypted: bytes) -> Path:
    """Write both members into an atomic, private outer tar."""
    path = Path(bundle)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        prefix=".codes-backup-", suffix=".tar", dir=path.parent,
    )
    os.close(fd)
    try:
        with tarfile.open(temporary, "w") as tar:
            for name, data in ((RECIPIENT_NAME, recipient), (INNER_NAME, encrypted)):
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


def _read_bundle(bundle: str) -> tuple[str, bytes]:
    """Read the recipient and the ciphertext from a bundle."""
    path = Path(bundle)
    if not path.is_file():
        raise SystemExit(f"bundle missing: {path}")
    try:
        with tarfile.open(path, "r") as tar:
            names = tar.getnames()
            missing = [n for n in (RECIPIENT_NAME, INNER_NAME) if n not in names]
            if missing:
                raise SystemExit(
                    f"bundle is missing members: {', '.join(missing)}. "
                    "A GPG bundle needs the key.py from before the age switch"
                )
            recipient = tar.extractfile(RECIPIENT_NAME).read().decode().strip()
            encrypted = tar.extractfile(INNER_NAME).read()
    except tarfile.TarError as failure:
        raise SystemExit(f"invalid bundle: {failure}") from failure
    return recipient, encrypted


def do_setup() -> None:
    """Generate the secret, print three shares, and store only the recipient."""
    secret = os.urandom(KEY_BYTES)
    recipient = recipient_of(derive_identity(secret))
    CONFIG.mkdir(parents=True, exist_ok=True)
    RECIPIENT.write_text(recipient + "\n")
    for index, share in enumerate(split(secret), 1):
        print(f"Share {index} ({index}):")
        print(share_to_words(share))
    print(f"Record three shares of {SHARE_WORDS} words. Any two restore the identity.")
    print(f"The recipient is in {RECIPIENT}; seal needs no shares.")
    print("The secret was generated, used once, and discarded.")


def _find_recipient(selected: Path) -> str:
    """Find the recipient beside the unlocked Codes or in the config directory."""
    for candidate in (selected / RECIPIENT_NAME, selected.parent / RECIPIENT_NAME, RECIPIENT):
        if candidate.is_file():
            return candidate.read_text().strip()
    raise SystemExit(
        f"recipient missing: put {RECIPIENT_NAME} beside the unlocked Codes "
        f"or run setup to create {RECIPIENT}"
    )


def do_seal(source: str, bundle: str) -> None:
    """Encrypt a directory to the recipient and write a self-contained bundle."""
    if not source and not sys.stdin.isatty():
        source = ask("Directory to seal:", mode="dir", start=OUTDIR)
    selected = Path(source).expanduser()
    source_path = selected / "Codes" if (selected / "Codes").is_dir() else selected
    if not source_path.is_dir():
        raise SystemExit(f"source missing: {source_path}")
    if not any(path.is_file() for path in source_path.rglob("*")):
        raise SystemExit(f"source contains no files: {source_path}")
    recipient = _find_recipient(selected)

    inner = io.BytesIO()
    with tarfile.open(fileobj=inner, mode="w") as tar:
        tar.add(source_path, arcname="Codes")
    encrypted = run_tool([AGE, "-r", recipient], data=inner.getvalue())
    written = _write_bundle(bundle, (recipient + "\n").encode(), encrypted)
    print("Sealed", written)


def _unlock_identity(recipient: str) -> str:
    """Ask for shares until they derive the bundle's identity."""
    for attempt in range(OPEN_ATTEMPTS):
        identity = derive_identity(get_two_shares())
        if recipient_of(identity) == recipient:
            return identity
        if attempt < OPEN_ATTEMPTS - 1:
            print("Shares did not unlock the backup. Try again.", file=sys.stderr)
    raise SystemExit("could not unlock the backup with the supplied shares")


def do_open(bundle: str, outdir: str) -> None:
    """Derive the identity from two shares and decrypt the Codes archive."""
    recipient, encrypted = _read_bundle(bundle)
    identity = _unlock_identity(recipient)
    with tempfile.NamedTemporaryFile(prefix="codes-", suffix=".age") as ciphertext:
        ciphertext.write(encrypted)
        ciphertext.flush()
        # The identity goes through stdin, so it never touches the disk
        data = run_tool([AGE, "-d", "-i", "-", ciphertext.name], data=identity.encode())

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
    (out / RECIPIENT_NAME).write_text(recipient + "\n")
    print("Output:", out)
    open_with_o(str(out))


def do_test() -> None:
    """Prove that a copied bundle opens with two shares and no local key files."""
    global CONFIG, RECIPIENT
    with tempfile.TemporaryDirectory(prefix="backup-key-test-") as root:
        base = Path(root)
        CONFIG = base / "config"
        RECIPIENT = CONFIG / RECIPIENT_NAME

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
        if not RECIPIENT.read_text().startswith("age1pq1"):
            raise SystemExit("self-test failed: recipient is not post-quantum")

        source = base / "Codes"
        source.mkdir()
        (source / "probe.txt").write_bytes(b"self-test payload")
        bundle = base / "codes-backup.tar"
        with contextlib.redirect_stdout(io.StringIO()):
            do_seal(str(source), str(bundle))

        copied = base / "copied" / "bundle.tar"
        copied.parent.mkdir()
        shutil.copyfile(bundle, copied)
        RECIPIENT.unlink()

        # A wrong pair first: shares 1 and 2 swapped in their labels
        answers = iter([
            f"2 {shares[0]}", f"1 {shares[1]}",
            f"3 {shares[2]}", f"1 {shares[0]}",
            f"1 {shares[0]}", f"2 {shares[1]}",
        ])
        original_ask = globals()["ask"]
        original_open = globals()["open_with_o"]
        globals()["ask"] = lambda prompt, **kwargs: next(answers)
        globals()["open_with_o"] = lambda path: None
        try:
            out = base / "unlocked"
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                do_open(str(copied), str(out))
            if not (out / RECIPIENT_NAME).is_file():
                raise SystemExit("self-test failed: recipient was not written to unlock")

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

        if (reopened / "Codes" / "probe.txt").read_bytes() != b"edited payload":
            raise SystemExit("self-test failed: second bundle did not restore edits")
        print("self-test passed: wrong shares are refused, unlock writes the recipient, "
              "and reseal needs no local key files")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "setup"
    if mode == "setup":
        do_setup()
    elif mode == "seal":
        do_seal(
            sys.argv[2] if len(sys.argv) > 2 else "",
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
        raise SystemExit("usage: key.py setup|seal|open|test")
