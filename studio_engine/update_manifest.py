"""Semantic version and signed GitHub release verification."""
from base64 import b64decode
from binascii import Error as Base64Error
from dataclasses import dataclass
import json
import re
from urllib.parse import quote

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


MANIFEST_NAME = 'origin-plot-studio-update.json'
SIGNATURE_NAME = 'origin-plot-studio-update.sig'
INSTALLER_LIMIT = 2 * 1024**3

_SEMVER = re.compile(
    r'(?P<core>(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*))'
    r'(?:-(?P<pre>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?'
    r'(?:\+(?P<build>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?',
)
_REPOSITORY = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?/[A-Za-z0-9_.-]+')
_SHA256 = re.compile(r'[0-9a-f]{64}')


def parse_version(value):
    """Return SemVer precedence, ignoring build metadata."""
    version = _SEMVER.fullmatch(value) if isinstance(value, str) and len(value) <= 100 else None
    if not version:
        raise ValueError(f'无效的版本号：{value}')
    core = tuple(map(int, version['core'].split('.')))
    pre = version['pre']
    parts = []
    for identifier in pre.split('.') if pre else ():
        if identifier.isdigit():
            if len(identifier) > 1 and identifier.startswith('0'):
                raise ValueError(f'预发布版本序号不能带前导零：{value}')
            parts.append((0, int(identifier)))
        else:
            parts.append((1, identifier))
    return (*core, pre is None, tuple(parts))


def valid_repository(repository):
    return bool(_REPOSITORY.fullmatch(repository) and repository.split('/', 1)[1] not in ('.', '..'))


def public_key_from_base64(key):
    try:
        return Ed25519PublicKey.from_public_bytes(b64decode(key, validate=True))
    except (Base64Error, ValueError, TypeError) as exc:
        raise ValueError('发布签名公钥格式无效。') from exc


def installer_name(version):
    parse_version(version)
    return f'OriginPlotStudio-{version}-x64.exe'


def release_asset_url(repository, tag, name):
    return f'https://github.com/{repository}/releases/download/{quote(tag, safe="")}/{quote(name, safe="")}'


@dataclass(frozen=True)
class UpdateRelease:
    version: str
    name: str
    url: str
    sha256: str
    size: int
    notes: str
    released_at: str


def find_asset(record, name):
    asset = next((asset for asset in record.get('assets', []) if isinstance(asset, dict)
                  and asset.get('name') == name and asset.get('state') == 'uploaded'), None)
    if asset is None:
        raise ValueError(f'该版本缺少更新文件 {name}。')
    return asset


def verified_release(repository, record, version, manifest_bytes, signature_bytes, public_key):
    release = verified_manifest(repository, record, version, manifest_bytes, signature_bytes, public_key)
    asset = find_asset(record, release.name)
    github_digest = asset.get('digest')
    if asset.get('size') != release.size or github_digest and github_digest != f'sha256:{release.sha256}':
        raise ValueError('GitHub 文件信息与已签名的清单不一致。')
    return release


def verified_manifest(repository, record, version, manifest_bytes, signature_bytes, public_key):
    """Accept executable metadata only after verification with the bundled public key."""
    try:
        signature = b64decode(signature_bytes.strip(), validate=True)
        public_key.verify(signature, manifest_bytes)
    except (Base64Error, InvalidSignature, ValueError, TypeError) as exc:
        raise ValueError('更新清单签名验证失败。') from exc
    try:
        payload = json.loads(manifest_bytes)
    except (ValueError, UnicodeError) as exc:
        raise ValueError('更新清单无法读取。') from exc
    if not isinstance(payload, dict) or type(payload.get('schema_version')) is not int or payload['schema_version'] != 1:
        raise ValueError('更新清单格式版本不受支持。')
    name, digest, size = (payload.get(key) for key in ('asset', 'sha256', 'size'))
    notes = payload.get('notes', '')
    signed_repo = payload.get('repository')
    if (not isinstance(signed_repo, str) or signed_repo.casefold() != repository.casefold()
            or payload.get('platform') != 'windows-x64'
            or payload.get('version') != version or name != installer_name(version)
            or not isinstance(digest, str) or not _SHA256.fullmatch(digest)
            or type(size) is not int or not 0 < size <= INSTALLER_LIMIT
            or not isinstance(notes, str) or len(notes) > 80_000):
        raise ValueError('更新清单中的仓库、平台、版本或安装包信息无效。')
    if record['tag_name'] != 'v' + version:
        raise ValueError('GitHub 发布标签与已签名的版本不一致。')
    return UpdateRelease(
        version, name, release_asset_url(repository, record['tag_name'], name), digest, size,
        notes, record.get('published_at') or '',
    )
