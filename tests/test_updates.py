from base64 import b64encode
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import quote
import json

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from studio_engine.update_manager import UpdateManager, _trusted_url
from studio_engine.update_manifest import MANIFEST_NAME, SIGNATURE_NAME, installer_name, parse_version


class UpdateManifestTest(TestCase):
    def test_semver_prerelease_order_and_build_metadata(self):
        labels = ['1.0.0-alpha', '1.0.0-alpha.1', '1.0.0-alpha.beta', '1.0.0-beta',
                  '1.0.0-beta.2', '1.0.0-beta.11', '1.0.0-rc.1', '1.0.0']
        self.assertEqual(sorted(reversed(labels), key=parse_version), labels)
        self.assertEqual(parse_version('1.0.0'), parse_version('1.0.0+build'))
        for label in ('v1.0.0', '01.0.0', '1.2.3-beta.03', '1.2.3+'):
            with self.subTest(label=label), self.assertRaises(ValueError):
                parse_version(label)

    def test_download_restricts_redirect_hosts_and_scheme(self):
        self.assertTrue(_trusted_url('https://release-assets.githubusercontent.com/file'))
        self.assertFalse(_trusted_url('http://github.com/file'))
        self.assertFalse(_trusted_url('https://github.com.example.org/file'))
        self.assertFalse(_trusted_url('https://else.invalid@github.com/file'))
        self.assertFalse(_trusted_url('https://github.com:8443/file'))


class _GitHub:
    """Deterministic release responses, signed with a disposable test key."""
    repository = 'owner/repository'
    when = '2026-11-27T00:00:00Z'

    def __init__(self):
        self.key = Ed25519PrivateKey.generate()
        self.public_key = b64encode(self.key.public_key().public_bytes_raw()).decode('ascii')
        self.records = []
        self.assets = {}
        self.requests = []

    def release(self, version, content=b'FAKE-INSTALLER' * 30000, **fields):
        name = installer_name(version)
        manifest = {
            'schema_version': 1, 'version': version, 'repository': self.repository, 'platform': 'windows-x64',
            'asset': name, 'size': len(content), 'sha256': sha256(content).hexdigest(), 'notes': '发布说明',
            **fields,
        }
        data = json.dumps(manifest, ensure_ascii=False).encode('utf-8')
        signature = b64encode(self.key.sign(data)) + b'\n'
        files = {MANIFEST_NAME: data, SIGNATURE_NAME: signature, name: content}
        tag = f'v{version}'
        self.records.append({'tag_name': tag, 'draft': False, 'prerelease': not parse_version(version)[3],
                             'assets': [{'name': key, 'state': 'uploaded', 'size': len(value)}
                                        for key, value in files.items()],
                             'published_at': self.when})
        for filename, data in files.items():
            self.assets[self.url(version, filename)] = data
        return content

    def url(self, version, name):
        tag = quote(f'v{version}', safe='')
        return f'https://github.com/{self.repository}/releases/download/{tag}/{quote(name, safe="")}'

    def __call__(self, url):
        self.requests.append(url)
        if url.startswith('https://api.github.com/'):
            return BytesIO(json.dumps(self.records).encode('utf-8'))
        payload = self.assets[url]
        if isinstance(payload, Exception):
            raise payload
        return payload() if callable(payload) else BytesIO(payload)


class UpdateManagerTest(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.github = _GitHub()
        self.installed = []

    def manager(self, version='1.0.0', portable=False):
        callback = None if portable else lambda *args: self.installed.append(args)
        return UpdateManager(self.root, version, self.github.repository, self.github.public_key, callback,
                             opener=self.github)

    def settled(self, manager):
        deadline = monotonic() + 3
        while monotonic() < deadline:
            state = manager.get_state()
            if state['phase'] not in {'checking', 'downloading'}:
                return state
            sleep(.01)
        self.fail(f'Worker did not settle: {manager.get_state()}')

    def test_signed_repository_and_platform_are_required(self):
        for fields in ({'repository': 'another/project'}, {'platform': 'windows-arm64'}):
            with self.subTest(fields=fields):
                self.github.records.clear()
                self.github.release('1.1.0', **fields)
                manager = self.manager()
                manager.check()
                state = self.settled(manager)
                self.assertEqual(state['phase'], 'error')
                self.assertFalse(state['can_download'])

    def test_parallel_preferences_merge_and_verified_package_survives_offline_restart(self):
        first = self.manager()
        second = self.manager()
        first.set_channel('beta')
        second.set_auto_check(False)
        reopened = self.manager()
        self.assertEqual(reopened.get_state()['channel'], 'beta')
        self.assertFalse(reopened.get_state()['auto_check'])
        self.github.release('1.1.0-beta.1')
        reopened.check()
        self.assertEqual(self.settled(reopened)['phase'], 'available')
        reopened.download()
        self.assertEqual(self.settled(reopened)['phase'], 'downloaded')
        offline = self.manager()
        with patch.object(offline, '_opener', side_effect=URLError('offline')):
            offline.check()
            self.assertEqual(self.settled(offline)['phase'], 'downloaded')
            path = Path(offline.verified_package()['package_path'])
            path.write_bytes(b'tampered')
            offline.check()
            self.assertEqual(self.settled(offline)['phase'], 'error')

    def test_signatures_prevent_modified_metadata(self):
        self.github.release('1.1.0')
        manifest = self.github.url('1.1.0', MANIFEST_NAME)
        self.github.assets[manifest] = self.github.assets[manifest].replace(b'1.1.0', b'1.1.9')
        manager = self.manager()
        manager.check()
        state = self.settled(manager)
        self.assertEqual(state['phase'], 'error')
        self.assertIn('签名', state['error'])
        self.assertFalse(state['can_download'])

    def test_public_feed_keeps_channels_and_skips_unpublished_tags(self):
        self.github.release('1.1.0')
        self.github.release('1.2.0-beta.2')
        feed = f'https://github.com/{self.github.repository}/releases.atom'
        prefix = f'https://github.com/{self.github.repository}/releases/tag/v'
        tags = ['1.2.0-beta.3', '1.1.0', '1.2.0-beta.2']
        atom = ('<feed xmlns="http://www.w3.org/2005/Atom">' +
                ''.join(f'<entry><link href="{prefix}{tag}"/></entry>' for tag in tags) + '</feed>')

        def opener(url):
            if url.startswith('https://api.github.com/'):
                raise HTTPError(url, 403, 'rate limited', {'X-RateLimit-Remaining': '0'}, None)
            if url == feed:
                return BytesIO(atom.encode())
            if url == self.github.url('1.2.0-beta.3', MANIFEST_NAME):
                raise HTTPError(url, 404, 'not found', {}, None)
            return self.github(url)

        stable = self.manager()
        stable._opener = opener
        stable.check()
        self.assertEqual(self.settled(stable)['version'], '1.1.0')
        stable.set_channel('beta')
        stable.check()
        self.assertEqual(self.settled(stable)['version'], '1.2.0-beta.2')
        stable.download()
        self.assertEqual(self.settled(stable)['phase'], 'downloaded')
        reopened = self.manager()
        with patch.object(reopened, '_opener', side_effect=URLError('offline')):
            reopened.check()
            self.assertEqual(self.settled(reopened)['phase'], 'downloaded')

    def test_feed_keeps_signature_validation(self):
        self.github.release('1.1.0')
        self.github.assets[self.github.url('1.1.0', SIGNATURE_NAME)] = b'independent-tampered-signature'
        manager = self.manager()
        manager._opener = lambda url: (
            BytesIO(f'<feed xmlns="http://www.w3.org/2005/Atom"><entry><link href="https://github.com/'
                    f'{self.github.repository}/releases/tag/v1.1.0"/></entry></feed>'.encode())
            if url.endswith('/releases.atom') else self.github(url))
        with patch.object(manager, '_candidate', side_effect=URLError('REST unavailable')):
            manager.check()
            state = self.settled(manager)
        self.assertEqual(state['phase'], 'error')
        self.assertIn('签名', state['error'])
        self.assertFalse(state['can_download'])

    def test_release_replay_cannot_trigger_download_or_install(self):
        self.github.release('1.0.0')
        manager = self.manager('1.1.0')
        manager.check()
        self.assertEqual(self.settled(manager)['phase'], 'current')
        self.assertFalse(manager.download()['can_download'])
        self.assertFalse(manager.install()['can_install'])
        self.assertFalse(self.installed)
        self.assertEqual(len(self.github.requests), 1)

    def test_current_release_details_and_channel_preferences(self):
        self.github.release('2.0.0-beta.12')
        self.github.release('1.0.0')
        manager = self.manager()
        manager.check()
        current = self.settled(manager)
        self.assertEqual((current['phase'], current['version'], current['released_at'], current['notes']),
                         ('current', '1.0.0', self.github.when, '发布说明'))
        self.assertFalse(current['can_download'])
        manager.set_auto_check(False)
        manager.set_channel('beta')
        manager = self.manager()
        state = manager.check(automatic=True)
        self.assertEqual((state['phase'], state['auto_check'], state['channel']), ('idle', False, 'beta'))
        manager.check()
        self.assertEqual(self.settled(manager)['version'], '2.0.0-beta.12')

    def test_verified_download_and_installer_handoff(self):
        content = self.github.release('1.1.0')
        manager = self.manager()
        manager.check()
        self.assertTrue(self.settled(manager)['can_download'])
        manager.download()
        state = self.settled(manager)
        self.assertEqual((state['phase'], state['progress']), ('downloaded', 100))
        self.assertTrue(state['can_install'])
        self.assertEqual(manager.install()['phase'], 'installing')
        deadline = monotonic() + 2
        while not self.installed and monotonic() < deadline:
            sleep(.005)
        package, version, digest = self.installed.pop()
        self.assertEqual((package.read_bytes(), version, digest), (content, '1.1.0', sha256(content).hexdigest()))
        self.assertEqual(manager.report_install('installed', '更新完成。')['phase'], 'installed')

    def test_portable_copy_cannot_dispatch_install(self):
        self.github.release('1.1.0')
        manager = self.manager(portable=True)
        manager.check()
        self.settled(manager)
        manager.download()
        state = self.settled(manager)
        self.assertEqual(state['phase'], 'downloaded')
        self.assertFalse(state['can_install'])
        self.assertTrue(state['install_reason'])
        self.assertTrue(state['can_reveal'])
        package = Path(manager.verified_package()['package_path'])
        with patch('studio_engine.origin_editor.open_folder') as open_folder:
            self.assertTrue(manager.verified_package(True)['package_opened'])
            open_folder.assert_called_once_with(package.parent)
            content = package.read_bytes()
            package.write_bytes(b'X' + content[1:])
            damaged = manager.verified_package(True)
            self.assertEqual(damaged['phase'], 'error')
            self.assertNotIn('package_path', damaged)
            self.assertTrue(damaged['can_download'])
            open_folder.assert_called_once()

    def test_staged_installer_is_reverified_before_execution(self):
        content = self.github.release('1.1.0')
        manager = self.manager()
        manager.check()
        self.settled(manager)
        manager.download()
        self.settled(manager)
        package, = list((self.root / 'updates').glob('*.exe'))
        package.write_bytes(b'X' + content[1:])
        manager.install()
        deadline = monotonic() + 2
        while manager.get_state()['phase'] == 'installing' and monotonic() < deadline:
            sleep(.005)
        state = manager.get_state()
        self.assertEqual(state['phase'], 'install_error')
        self.assertTrue(state['can_download'])
        self.assertFalse(state['can_install'])
        self.assertFalse(self.installed)

    def test_network_loss_and_wrong_bytes_allow_retry(self):
        content = self.github.release('1.1.0')
        url = self.github.url('1.1.0', installer_name('1.1.0'))
        manager = self.manager()
        manager.check()
        self.settled(manager)
        for failure in (URLError('offline'), content[1:] + b'!'):
            self.github.assets[url] = failure
            manager.download()
            state = self.settled(manager)
            self.assertEqual(state['phase'], 'error')
            self.assertTrue(state['can_download'])
            self.assertFalse(list((self.root / 'updates').glob('*.part')))
        self.github.assets[url] = content
        manager.download()
        self.assertTrue(self.settled(manager)['can_install'])

    def test_cancel_discards_partial_download_and_can_retry(self):
        content = self.github.release('1.1.0')
        url = self.github.url('1.1.0', installer_name('1.1.0'))
        ready, unblock = Event(), Event()

        class SlowResponse(BytesIO):
            def read(self, count=-1):
                ready.set()
                unblock.wait(2)
                return super().read(count)

        manager = self.manager()
        manager.check()
        self.settled(manager)
        self.github.assets[url] = lambda: SlowResponse(content)
        manager.download()
        self.assertTrue(ready.wait(2))
        self.assertTrue(manager.get_state()['can_cancel'])
        manager.cancel()
        unblock.set()
        state = self.settled(manager)
        self.assertEqual(state['phase'], 'cancelled')
        self.assertTrue(state['can_download'])
        self.assertFalse(list((self.root / 'updates').iterdir()))

    def test_unconfigured_build_never_contacts_network(self):
        updater = UpdateManager(self.root, '1.0.0', self.github.repository, opener=self.github)
        state = updater.check()
        self.assertEqual(state['phase'], 'unconfigured')
        self.assertFalse(state['enabled'])
        self.assertFalse(self.github.requests)
