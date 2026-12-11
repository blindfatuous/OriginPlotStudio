"""Background update checks, downloads and verified installer handoff."""
from base64 import b64decode, b64encode
from hashlib import sha256
from pathlib import Path
from threading import Event, RLock, Thread
from time import monotonic, time
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree
import json
import logging
import os
import tempfile

from .update_manifest import (
    MANIFEST_NAME, SIGNATURE_NAME, find_asset, parse_version, public_key_from_base64,
    release_asset_url, valid_repository, verified_manifest, verified_release,
)
from .runtime_paths import lock_file, write_json


log = logging.getLogger(__name__)
_TRUSTED_HOSTS = {
    'api.github.com', 'github.com', 'release-assets.githubusercontent.com',
    'objects.githubusercontent.com', 'github-releases.githubusercontent.com',
}
_ACTIVE = {'checking', 'downloading', 'installing'}
_CHUNK = 128 * 1024
_MAX_OFFLINE_AGE = 30 * 24 * 60 * 60


def _trusted_url(url):
    parts = urlsplit(url)
    return (parts.scheme == 'https' and parts.netloc.casefold() in _TRUSTED_HOSTS
            and parts.hostname in _TRUSTED_HOSTS)


class _DownloadRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _trusted_url(newurl):
            raise URLError('GitHub 返回了不受信任的下载地址。')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url):
    if not _trusted_url(url):
        raise URLError('更新地址不受信任。')
    headers = {'User-Agent': 'OriginPlotStudio-Updater'}
    if urlsplit(url).hostname == 'api.github.com':
        headers['Accept'] = 'application/vnd.github+json'
    if url.endswith('/releases.atom'):
        headers['Cache-Control'] = 'no-cache'
    return build_opener(_DownloadRedirects()).open(Request(url, headers=headers), timeout=12)


class _Cancelled(Exception):
    pass


class _UnpublishedTag(Exception):
    pass


def _rate_limited(exc):
    return exc.code == 429 or (exc.code == 403 and exc.headers is not None
                               and (exc.headers.get('X-RateLimit-Remaining') == '0'
                                    or bool(exc.headers.get('Retry-After'))))


def _message(exc):
    if isinstance(exc, HTTPError):
        if _rate_limited(exc):
            return 'GitHub 暂时限制了更新请求。请稍后重试。'
        return (f'GitHub 返回 HTTP {exc.code}。'
                '请确认发布仓库为公开且版本文件已发布，或稍后重试。')
    if isinstance(exc, (URLError, TimeoutError)):
        return '无法连接 GitHub 更新服务。请检查网络连接并重试。'
    return str(exc) or type(exc).__name__


def _settings(path):
    try:
        config = json.loads(path.read_text(encoding='utf-8'))
    except (ValueError, OSError):
        config = None
    if not isinstance(config, dict):
        config = {}
    return config.get('auto_check', True) is not False, 'beta' if config.get('channel') == 'beta' else 'stable'


class UpdateManager:
    def __init__(self, data_root, current_version, repository='', public_key='', install_callback=None,
                 *, opener=_open):
        self._lock = RLock()
        self._cancel = Event()
        self._current = current_version
        self._current_key = parse_version(current_version)
        self._repo = repository.strip()
        self._public_key = None
        self._install = install_callback
        self._opener = opener
        self._cache = Path(data_root) / 'updates'
        self._settings = Path(data_root) / 'update-settings.json'
        self._auto_check, self._channel = _settings(self._settings)
        self._phase = 'unconfigured'
        self._error = ''
        self._message = '本版本未配置更新仓库及签名公钥。'
        self._release = None
        self._staged = None
        self._receipt_data = None
        self._bytes = 0
        self._speed = 0
        if self._repo and public_key:
            try:
                if not valid_repository(self._repo):
                    raise ValueError('更新仓库必须使用 owner/repository 格式。')
                self._public_key = public_key_from_base64(public_key.strip())
                self._phase, self._message = 'idle', ''
            except ValueError as exc:
                self._error = str(exc)

    def enabled(self):
        return self._public_key is not None

    def get_state(self):
        with self._lock:
            active = self._phase in _ACTIVE
            checking_or_downloading = self._phase in {'checking', 'downloading'}
            release = self._release
            size = release.size if release else 0
            newer = release is not None and parse_version(release.version) > self._current_key
            return {
                'ok': True, 'current_version': self._current, 'repository': self._repo,
                'version': release.version if release else '', 'enabled': self.enabled(),
                'auto_check': self._auto_check, 'channel': self._channel,
                'phase': self._phase, 'error': self._error, 'message': self._message,
                'notes': release.notes if release else '',
                'released_at': release.released_at if release else '',
                'downloaded_bytes': self._bytes, 'total_bytes': size, 'speed_bps': self._speed,
                'progress': round(100 * self._bytes / size, 1) if size else 0,
                'can_check': self.enabled() and not active,
                'can_download': not active and newer and self._staged is None,
                'can_cancel': checking_or_downloading and not self._cancel.is_set(),
                'can_install': not active and newer and self._staged is not None and self._install is not None,
                'can_reveal': not active and newer and self._staged is not None,
                'install_reason': '此工作台以便携方式运行。下载后可打开已校验的安装包位置并手动安装。'
                                  if self._install is None else '',
            }

    def _persist(self, **change):
        with lock_file(self._settings.with_suffix('.lock')):
            auto, channel = _settings(self._settings)
            config = {'auto_check': auto, 'channel': channel, **change}
            write_json(self._settings, config)
        self._auto_check = config['auto_check']
        return config['channel']

    def set_auto_check(self, enabled):
        with self._lock:
            if not isinstance(enabled, bool):
                raise ValueError('自动检查设置必须为开启或关闭。')
            self._persist(auto_check=enabled)
            return self.get_state()

    def set_channel(self, channel):
        with self._lock:
            if channel not in {'stable', 'beta'}:
                raise ValueError('请选择稳定版或测试版更新渠道。')
            if self._phase not in _ACTIVE:
                channel = self._persist(channel=channel)
                if channel != self._channel:
                    self._channel = channel
                    self._reset_release()
                    self._set_phase('idle' if self.enabled() else 'unconfigured')
                    if not self.enabled():
                        self._message = '本版本未配置更新仓库及签名公钥。'
            return self.get_state()

    def _set_phase(self, phase, message='', error=''):
        self._phase, self._message, self._error = phase, message, error

    def _reset_release(self):
        self._release = self._staged = None
        self._receipt_data = None
        self._bytes = self._speed = 0

    def _start(self, phase, target):
        self._cancel.clear()
        self._set_phase(phase)
        try:
            Thread(target=target, daemon=True, name=f'origin-update-{phase}').start()
        except RuntimeError as exc:
            self._set_phase('error', error=_message(exc))
        return self.get_state()

    def check(self, automatic=False):
        with self._lock:
            if not self.enabled() or self._phase in _ACTIVE:
                return self.get_state()
            self._auto_check, self._channel = _settings(self._settings)
            if automatic and not self._auto_check:
                return self.get_state()
            self._reset_release()
            return self._start('checking', self._check)

    def download(self):
        with self._lock:
            if not self.get_state()['can_download']:
                return self.get_state()
            self._bytes = self._speed = 0
            return self._start('downloading', self._download)

    def cancel(self):
        with self._lock:
            if self.get_state()['can_cancel']:
                self._cancel.set()
                self._message = '正在取消操作…'
            return self.get_state()

    def install(self):
        with self._lock:
            if not self.get_state()['can_install']:
                return self.get_state()
            return self._start('installing', self._launch_installer)

    def verified_package(self, reveal=False):
        with self._lock:
            if not self.get_state()['can_reveal']:
                raise ValueError('请先下载并校验更新包。')
            path = self._staged
            try:
                matches = self._matches_file(path, self._release)
            except OSError:
                matches = False
            if not matches:
                self._staged, self._bytes = None, 0
                self._set_phase('error', error='安装包已移动或校验失败，请重新下载。')
                return self.get_state()
            opened = False
            if reveal:
                try:
                    from .origin_editor import open_folder
                    open_folder(path.parent)
                    opened = True
                except OSError:
                    log.info('Could not open verified installer folder', exc_info=True)
            return {**self.get_state(), 'package_path': str(path), 'package_opened': opened}

    def report_install(self, outcome, message=''):
        if outcome not in {'installed', 'install_error'}:
            raise ValueError('无法识别安装状态。')
        with self._lock:
            if self._phase not in _ACTIVE or self._phase == 'installing':
                self._set_phase(outcome, message if outcome == 'installed' else '',
                                message if outcome == 'install_error' else '')
            return self.get_state()

    def _checkpoint(self):
        if self._cancel.is_set():
            raise _Cancelled()

    def _read(self, url, limit):
        self._checkpoint()
        payload = bytearray()
        with self._opener(url) as response:
            while True:
                self._checkpoint()
                block = response.read(min(_CHUNK, limit - len(payload) + 1))
                if not block:
                    return bytes(payload)
                payload.extend(block)
                if len(payload) > limit:
                    raise ValueError('GitHub 更新元数据超过大小限制。')

    def _candidate(self):
        # Limit requests to four pages of public releases to bound checks on
        # repositories with very long histories.
        candidate = None
        best = None
        for page in range(1, 5):
            url = f'https://api.github.com/repos/{self._repo}/releases?per_page=30&page={page}'
            batch = json.loads(self._read(url, 4 * 1024**2))
            if not isinstance(batch, list):
                raise ValueError('无法读取 GitHub 发布列表。')
            for record in batch:
                if not isinstance(record, dict) or record.get('draft') is not False:
                    continue
                tag = record.get('tag_name', '')
                version = tag[1:] if isinstance(tag, str) and tag.startswith('v') else tag
                try:
                    key = parse_version(version)
                except ValueError:
                    continue
                prerelease = not key[3]
                if record.get('prerelease') is not prerelease or (self._channel == 'stable' and prerelease):
                    continue
                if best is None or key > best:
                    candidate = record, version
                    best = key
            if len(batch) < 30:
                break
        return candidate

    def _feed_records(self):
        prefix = f'https://github.com/{self._repo}/releases/tag/'
        payload = self._read(f'https://github.com/{self._repo}/releases.atom', 2 * 1024**2)
        try:
            feed = ElementTree.fromstring(payload)
        except ElementTree.ParseError as exc:
            raise ValueError('无法读取 GitHub 发布源。') from exc
        if feed.tag != '{http://www.w3.org/2005/Atom}feed':
            raise ValueError('无法读取 GitHub 发布源。')
        versions = {}
        for entry in feed.findall('{*}entry'):
            link = entry.find('{*}link')
            href = link.get('href', '') if link is not None else ''
            if not href.startswith(prefix):
                continue
            tag = unquote(href[len(prefix):])
            if not tag.startswith('v'):
                continue
            try:
                key = parse_version(tag[1:])
            except ValueError:
                continue
            if self._channel == 'stable' and not key[3]:
                continue
            versions[tag] = (key, {'tag_name': tag, 'published_at': entry.findtext('{*}published') or ''})
        return [item[1] for item in sorted(versions.values(), key=lambda item: item[0], reverse=True)]

    def _load_release(self):
        try:
            candidate = self._candidate()
        except (URLError, TimeoutError) as exc:
            if isinstance(exc, HTTPError) and not (_rate_limited(exc) or exc.code >= 500):
                raise
            # GitHub's public Atom feed is served independently of its REST API.
            records = self._feed_records()
            if not records:
                raise
            for record in records:
                version = record['tag_name'][1:]
                if parse_version(version) < self._current_key:
                    return None
                try:
                    return self._load_manifest(record, version, use_feed=True)
                except _UnpublishedTag:
                    continue
            raise
        if candidate is not None and parse_version(candidate[1]) >= self._current_key:
            return self._load_manifest(*candidate)
        return None

    def _load_manifest(self, record, version, *, use_feed=False):
        if not use_feed:
            for filename in (MANIFEST_NAME, SIGNATURE_NAME):
                find_asset(record, filename)
        tag = record['tag_name']
        try:
            manifest = self._read(release_asset_url(self._repo, tag, MANIFEST_NAME), 256 * 1024)
        except HTTPError as exc:
            # The feed can include a Git tag that has no published release.
            if use_feed and exc.code == 404:
                raise _UnpublishedTag() from exc
            raise
        signature = self._read(release_asset_url(self._repo, tag, SIGNATURE_NAME), 4096)
        verify = verified_manifest if use_feed else verified_release
        release = verify(self._repo, record, version, manifest, signature, self._public_key)
        return release, (record, version, manifest, signature)

    def _cached_file(self, release):
        # Content-addressed filenames ensure a republished version never reuses
        # different bytes in a verified download.
        return self._cache / f'{release.sha256[:16]}-{release.name}'

    def _matches_file(self, path, release):
        if not path.is_file() or path.stat().st_size != release.size:
            return False
        digest = sha256()
        with path.open('rb') as stream:
            for chunk in iter(lambda: stream.read(_CHUNK), b''):
                self._checkpoint()
                digest.update(chunk)
        return digest.hexdigest() == release.sha256

    def _receipt(self):
        return self._cache / f'verified-{self._channel}.json'

    def _save_receipt(self, record, version, manifest, signature):
        try:
            write_json(self._receipt(), {'checked_at': time(), 'version': version,
                                        'record': {key: record[key] for key in ('tag_name', 'assets', 'published_at')
                                                   if key in record},
                                        'manifest': b64encode(manifest).decode('ascii'),
                                        'signature': b64encode(signature).decode('ascii')})
        except OSError:
            log.warning('Verified update metadata could not be cached', exc_info=True)

    def _restore_offline(self):
        try:
            with self._receipt().open('rb') as stream:
                saved = json.loads(stream.read(512 * 1024))
            if not 0 <= time() - saved['checked_at'] <= _MAX_OFFLINE_AGE:
                return False
            version = saved['version']
            key = parse_version(version)
            if key <= self._current_key or (not key[3] and self._channel == 'stable'):
                return False
            record = saved['record']
            if record['tag_name'] != 'v' + version:
                return False
            verify = verified_release if 'assets' in record else verified_manifest
            release = verify(self._repo, record, version, b64decode(saved['manifest'], validate=True),
                             b64decode(saved['signature'], validate=True), self._public_key)
            local = self._cached_file(release)
            if not self._matches_file(local, release):
                return False
        except (KeyError, AttributeError, TypeError, ValueError, OSError):
            return False
        with self._lock:
            self._checkpoint()
            self._release, self._staged, self._bytes = release, local, release.size
            self._set_phase('downloaded', '当前无法联网，已重新验签并校验缓存安装包。')
        return True

    def _check(self):
        try:
            found = self._load_release()
            if found is None:
                with self._lock:
                    self._checkpoint()
                    self._receipt().unlink(missing_ok=True)
                    self._set_phase('current', '已是此更新渠道中的最新版本。')
                return
            release, receipt = found
            if parse_version(release.version) == self._current_key:
                with self._lock:
                    self._checkpoint()
                    self._receipt().unlink(missing_ok=True)
                    self._release = release
                    self._set_phase('current', '已是此更新渠道中的最新版本。')
                return
            local = self._cached_file(release)
            cached = self._matches_file(local, release)
            with self._lock:
                self._checkpoint()
                self._receipt_data = receipt
                self._release = release
                if cached:
                    self._save_receipt(*self._receipt_data)
                    self._staged = local
                    self._bytes = release.size
                    self._set_phase('downloaded', '已核对缓存中的安装程序。')
                else:
                    self._set_phase('available', '发现新版本。')
        except HTTPError as exc:
            if _rate_limited(exc) or exc.code >= 500:
                try:
                    if self._restore_offline():
                        return
                except _Cancelled:
                    pass
            self._failed(exc)
        except (URLError, TimeoutError) as exc:
            try:
                if self._restore_offline():
                    return
            except _Cancelled:
                pass
            self._failed(exc)
        except (ValueError, OSError, _Cancelled) as exc:
            self._failed(exc)
        except Exception as exc:
            log.exception('Unexpected error while checking updates')
            self._failed(exc)

    def _failed(self, exc, phase='error'):
        with self._lock:
            self._speed = 0
            if self._cancel.is_set() or isinstance(exc, _Cancelled):
                self._set_phase('cancelled', '已取消。')
            else:
                self._set_phase(phase, error=_message(exc))

    def _download(self):
        release = self._release
        try:
            self._cache.mkdir(parents=True, exist_ok=True)
            destination = self._cached_file(release)
            temp = tempfile.NamedTemporaryFile(dir=self._cache, prefix='.download-', suffix='.part', delete=False)
            pending = Path(temp.name)
            try:
                self._receive(release, temp)
                # The completion and cancellation decision must be atomic.
                with self._lock:
                    self._checkpoint()
                    os.replace(pending, destination)
                    self._staged = destination
                    self._bytes = release.size
                    self._speed = 0
                    if self._receipt_data:
                        self._save_receipt(*self._receipt_data)
                    self._set_phase('downloaded', '下载完成，安装程序已通过 SHA256 验证。')
            finally:
                temp.close()
                pending.unlink(missing_ok=True)
        except (ValueError, OSError, _Cancelled) as exc:
            self._failed(exc)
        except Exception as exc:
            log.exception('Unexpected error while downloading update')
            self._failed(exc)

    def _receive(self, release, temp):
        downloaded, rate_bytes = 0, 0
        start = last = monotonic()
        digest = sha256()
        self._checkpoint()
        with temp, self._opener(release.url) as response:
            while True:
                self._checkpoint()
                block = response.read(min(_CHUNK, release.size - downloaded + 1))
                if not block:
                    break
                downloaded += len(block)
                if downloaded > release.size:
                    raise ValueError('安装包大小超过签名清单中的记录。')
                temp.write(block)
                digest.update(block)
                now = monotonic()
                with self._lock:
                    self._bytes = downloaded
                    if now - last >= .25:
                        self._speed = round((downloaded - rate_bytes) / (now - last))
                        last, rate_bytes = now, downloaded
                    elif last == start:
                        self._speed = round(downloaded / max(.01, now - start))
            temp.flush()
            os.fsync(temp.fileno())
        if downloaded != release.size or digest.hexdigest() != release.sha256:
            raise ValueError('安装包未通过完整性校验，请重新下载。')

    def _launch_installer(self):
        with self._lock:
            path, release = self._staged, self._release
        try:
            if not self._matches_file(path, release):
                with self._lock:
                    self._staged, self._bytes = None, 0
                raise ValueError('暂存安装包已损坏或移除，请重新下载。')
            self._install(path, release.version, release.sha256)
        except Exception as exc:
            self._failed(exc, 'install_error')
