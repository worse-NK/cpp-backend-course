"""Distribution safety and project-subpath checks; no deployment or live browser."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
import zipfile
from unittest.mock import patch

import build_publication as public
from web_security import secure_html


class Publication(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files, cls.stations = public.collect()

    def test_full_course_and_no_private_source_tree(self):
        expected={p.stem for p in (public.ROOT/'content').glob('station*.json')}
        self.assertEqual({s['meta']['id'] for s in self.stations}, expected)
        self.assertTrue({'station11','station12','station13','station14'} <= expected)
        self.assertIn('station5-linux', {s['meta']['id'] for s in self.stations})
        self.assertIn('station7-netlab', {s['meta']['id'] for s in self.stations})
        self.assertIn('station7-traffic', {s['meta']['id'] for s in self.stations})
        self.assertIn('index.html', self.files)
        self.assertIn('.nojekyll', self.files)
        for station in self.stations:
            self.assertIn('roadmap/' + station['meta']['sourceFile'], self.files)
            self.assertIn('roadmap/generated/' + station['meta']['id'] + '.data.js', self.files)
        for name in self.files:
            self.assertFalse(set(Path(name).parts) &
                             {'content', 'tools', 'tests', 'templates', '__pycache__', '.git', '.aws', '.codex'})
            self.assertNotIn('REVIEW', name)
            self.assertNotIn('CHECKLIST', name)
        self.assertIn('roadmap/vendor/sqljs/LICENSE', self.files)
        self.assertIn('roadmap/examples/station9/verify.py', self.files)

    def test_links_and_runtime_dependency_disclosure(self):
        result = public.check_release(self.files, self.stations)
        self.assertGreater(result['local_links_checked'], 500)
        self.assertTrue(any('unpkg.com/react@18.3.1' in url
                            for url in result['external_runtime_resources']))
        self.assertIn('unpkg.com', self.files['README.md'].decode())
        self.assertIn('roadmap/cpp_backend_roadmap.html', self.files['index.html'].decode())
        self.assertIn('location.search + location.hash', self.files['index.html'].decode())

    def test_syntax_reference_is_offline_ready_and_separate_from_station_progress(self):
        name = 'roadmap/cpp_syntax.html'
        self.assertIn(name, self.files)
        self.assertNotIn('cpp_syntax.html', {s['meta']['sourceFile'] for s in self.stations})
        for asset in ('assets/cpp-syntax.css', 'assets/cpp-syntax-return.js'):
            self.assertEqual(self.files['roadmap/' + asset], public.source_bytes(asset))
            self.assertIn(asset.encode(), self.files[name])
        self.assertEqual(self.files[name], secure_html(public.source_bytes('cpp_syntax.html'),
                                                      name=name, files=self.files))
        self.assertNotRegex(self.files[name].decode(), r'<(?:script|link|img)\b[^>]+(?:src|href)="(?:https?:)?//')
        self.assertFalse(any('authoring' in Path(path).parts for path in self.files))

    def test_https_journey_is_shipped_with_local_dependencies_not_its_template(self):
        name = 'roadmap/https_journey_lab.html'
        self.assertIn(name, self.files)
        self.assertEqual(self.files[name], secure_html(
            public.render_https_journey(), name=name, files=self.files, mode='web'))
        for asset in ('https-journey-model.js', 'https-journey-lab.js', 'https-journey-lab.css'):
            target = 'roadmap/assets/' + asset
            self.assertIn(target, self.files)
            self.assertEqual(self.files[target], public.source_bytes('assets/' + asset))
        self.assertNotIn('roadmap/templates/https_journey_lab.html', self.files)
        self.assertNotRegex(self.files[name].decode(), r'<(?:script|link)\b[^>]+(?:src|href)="https?://')

    def test_https_journey_is_rendered_fresh_instead_of_shipping_stale_html(self):
        original = public.source_bytes
        def stale_page(name):
            return b'<html><head></head><body>stale HTTPS laboratory</body></html>' if name == 'https_journey_lab.html' else original(name)
        with patch.object(public, 'source_bytes', side_effect=stale_page):
            files, _ = public.collect()
        self.assertEqual(files['roadmap/https_journey_lab.html'], self.files['roadmap/https_journey_lab.html'])
        self.assertNotIn(b'stale HTTPS laboratory', files['roadmap/https_journey_lab.html'])

    def test_cpp23_downloads_keep_dependencies_and_exclude_local_toolchains(self):
        for name in ('s7-endian-frame.cpp', 's8-expected-http.cpp',
                     's15-endian-regression.cpp', 'README.md'):
            self.assertIn('roadmap/examples/cpp23/' + name, self.files)
        self.assertIn('roadmap/examples/station15/frame_parser.hpp', self.files)
        self.assertTrue(all('.toolchains' not in Path(name).parts for name in self.files))

    def test_missing_learner_download_is_rejected(self):
        files = dict(self.files)
        del files['roadmap/examples/interview_gaps/capacity.js']
        with self.assertRaisesRegex(ValueError, 'Missing published target'):
            public.check_release(files, self.stations)

    def test_only_exact_synthetic_traffic_is_publishable(self):
        name = 'roadmap/examples/traffic-analysis/traffic_http_ok.pcap'
        self.assertIn(name, self.files)
        files = dict(self.files)
        changed = bytearray(files[name])
        changed[-1] ^= 1
        files[name] = bytes(changed)
        with self.assertRaisesRegex(ValueError, 'Synthetic teaching capture differs'):
            public.check_release(files, self.stations)

    def test_real_tcp_captures_keep_reviewed_origin_and_hashes(self):
        name = 'roadmap/examples/tcp-observation/captures/loss.pcap'
        files = dict(self.files)
        self.assertIn(name, files)
        mutated = bytearray(files[name]); mutated[-1] ^= 1
        files[name] = bytes(mutated)
        with self.assertRaisesRegex(ValueError, 'Real TCP capture differs'):
            public.check_release(files, self.stations)
        files = dict(self.files)
        name = 'roadmap/examples/tcp-observation/captures/report.json'
        report = json.loads(files[name]); report['environment']['external_nic'] = True
        files[name] = json.dumps(report).encode()
        with self.assertRaisesRegex(ValueError, 'manifest differs'):
            public.check_release(files, self.stations)

    def test_absolute_resource_path_is_rejected_on_project_pages(self):
        files = dict(self.files)
        files['index.html'] += b'<script src="/assets/site.js"></script>'
        with self.assertRaisesRegex(ValueError, 'Root URL breaks project Pages'):
            public.check_release(files, self.stations)

    def test_invalid_theory_anchor_is_rejected(self):
        stations = copy.deepcopy(self.stations)
        stations[0]['theory'][0]['blocks'].append({
            'type': 'text', 'html': '<a href="cpp_station0_oop_basics.html#section=not-a-section">test</a>'})
        with self.assertRaisesRegex(ValueError, 'Unknown theory section'):
            public.check_release(self.files, stations)

    def test_private_paths_are_rejected_without_printing_them(self):
        files = dict(self.files)
        files['README.md'] += b'\nfile:///home/example/private.txt'
        with self.assertRaisesRegex(ValueError, 'Potential private path'):
            public.check_release(files, self.stations)

    def test_reproducible_zip_matches_only_release_files(self):
        with tempfile.TemporaryDirectory(prefix='cpp-course-publish-') as work:
            out = Path(work) / 'github-pages'
            first = public.write_release(out)
            archive = Path(work) / public.ARCHIVE_NAME
            with zipfile.ZipFile(archive) as packed:
                self.assertEqual(set(packed.namelist()), {'github-pages/' + p for p in self.files})
                for name, data in self.files.items():
                    self.assertEqual((out / name).read_bytes(), data)
                    self.assertEqual(packed.read('github-pages/' + name), data)
            second = public.write_release(out)
            self.assertEqual(first['archive_sha256'], second['archive_sha256'])
            self.assertEqual(first['file_count'], len(self.files))
            self.assertTrue((Path(work) / public.INSTRUCTIONS_NAME).is_file())
            report = json.loads((Path(work) / public.MANIFEST_NAME).read_text())
            self.assertEqual(report['archive_sha256'], public.digest(archive.read_bytes()))

    def test_manually_edited_release_is_not_overwritten(self):
        with tempfile.TemporaryDirectory(prefix='cpp-course-publish-') as work:
            out = Path(work) / 'github-pages'
            public.write_release(out)
            page = out / 'index.html'
            page.write_text('user edit')
            with self.assertRaisesRegex(ValueError, 'edited manually'):
                public.write_release(out)
            self.assertEqual(page.read_text(), 'user edit')

    def test_unmanaged_folder_is_not_cleaned_or_overwritten(self):
        with tempfile.TemporaryDirectory(prefix='cpp-course-publish-') as work:
            out = Path(work) / 'github-pages'
            out.mkdir()
            user_file = out / 'notes.txt'
            user_file.write_text('keep me')
            with self.assertRaisesRegex(ValueError, 'Unmanaged files'):
                public.write_release(out)
            self.assertEqual(user_file.read_text(), 'keep me')
        with tempfile.TemporaryDirectory(prefix='cpp-course-publish-') as work:
            user_file = Path(work) / 'keep.txt'
            user_file.write_text('keep me')
            (Path(work) / public.INSTRUCTIONS_NAME).symlink_to(user_file)
            with self.assertRaisesRegex(ValueError, 'Unsafe output file'):
                public.write_release(Path(work) / 'github-pages')
            self.assertEqual(user_file.read_text(), 'keep me')


if __name__ == '__main__':
    unittest.main()
