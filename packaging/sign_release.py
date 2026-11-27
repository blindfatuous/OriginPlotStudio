"""Create and sign the metadata consumed by the desktop updater."""

import argparse
import base64
import binascii
import hashlib
import json
import os
from pathlib import Path
import re

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = "origin-plot-studio-update.json"
SIGNATURE = "origin-plot-studio-update.sig"
SECRET = "ORIGIN_UPDATE_SIGNING_KEY"
SEMVER = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
                    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?\Z")
REPOSITORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+\Z")


def _encode(data):
    return base64.b64encode(data).decode("ascii")


def _public_key(key):
    data = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return _encode(data)


def generate_key(path):
    if path.resolve().is_relative_to(ROOT):
        raise ValueError("Save the private key outside the repository.")
    key = Ed25519PrivateKey.generate()
    private = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())
    with os.fdopen(os.open(path, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600), "w", encoding="ascii") as output:
        output.write(_encode(private) + "\n")
    print(_public_key(key))


def load_private_key():
    try:
        raw = base64.b64decode(os.environ[SECRET].strip(), validate=True)
        key = serialization.load_pem_private_key(raw, password=None)
    except (KeyError, binascii.Error, ValueError, TypeError):
        raise ValueError(f"{SECRET} must contain a base64 encoded Ed25519 PKCS#8 PEM key.") from None
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError(f"{SECRET} contains a different private key type.")
    return key


def sign_release(version_file, output, tag, notes, key):
    config = json.loads(version_file.read_text(encoding="utf-8-sig"))
    version = config["version"]
    repository = config["repository"]
    match = SEMVER.fullmatch(version)
    if not match or tag != "v" + version:
        raise ValueError("The tag must be v followed by the version in version.json.")
    prerelease = match.group(4)
    if prerelease and any(part.isdigit() and len(part) > 1 and part.startswith("0")
                          for part in prerelease.split(".")):
        raise ValueError("Pre-release numeric identifiers cannot have leading zeroes.")
    if not REPOSITORY.fullmatch(repository):
        raise ValueError("Set repository in version.json to a valid owner/repository.")
    github_repository = os.environ.get("GITHUB_REPOSITORY")
    if github_repository and repository.lower() != github_repository.lower():
        raise ValueError("version.json targets a different GitHub repository.")
    if config["public_key"] != _public_key(key):
        raise ValueError("The signing key does not match the public key embedded in the app.")

    asset = f"OriginPlotStudio-{version}-x64.exe"
    installer = output / asset
    with installer.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
        size = os.fstat(stream.fileno()).st_size
    if size <= 0:
        raise ValueError("The installer is empty.")

    manifest = {
        "schema_version": 1,
        "repository": repository,
        "platform": "windows-x64",
        "version": version,
        "asset": asset,
        "sha256": digest,
        "size": size,
    }
    if notes:
        if len(notes.encode("utf-8")) > 8192:
            raise ValueError("Signed release notes must be at most 8192 UTF-8 bytes.")
        manifest["notes"] = notes
    payload = (json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    signature = key.sign(payload)
    (output / MANIFEST).write_bytes(payload)
    (output / SIGNATURE).write_bytes(base64.b64encode(signature) + b"\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    generate = commands.add_parser("generate-key", help="Generate a signing key and print only the public key")
    generate.add_argument("--private-key-file", type=Path, required=True)
    sign = commands.add_parser("sign", help="Sign the update metadata for a built installer")
    sign.add_argument("--tag", required=True)
    sign.add_argument("--version-file", type=Path, default=ROOT / "version.json")
    sign.add_argument("--output", type=Path, default=ROOT / "release-dist")
    sign.add_argument("--notes-file", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "generate-key":
            generate_key(args.private_key_file)
        else:
            notes = args.notes_file.read_text(encoding="utf-8-sig").strip() if args.notes_file else ""
            sign_release(args.version_file, args.output, args.tag, notes, load_private_key())
    except (KeyError, OSError, TypeError, ValueError) as exc:
        parser.exit(1, f"release signing: {exc}\n")


if __name__ == "__main__":
    main()
