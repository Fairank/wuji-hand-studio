"""Strict verification of synthetic Windows archives, no real CLI."""
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import native_cli_update as update
import test_native_cli_update as fixtures
from cli_release_store import ReleaseStoreError


class VerifiedIndexTests(unittest.TestCase):
    def setUp(self):
        fixtures.ManagedNativeTests.setUp(self)
        cache=patch.object(update,'_zip_members',update.OrderedDict())
        cache.start()
        self.addCleanup(cache.stop)
        current=fixtures.ManagedNativeTests.prepared(self)
        self.folder=Path(current['directory'])
        self.archive=self.folder/current['paths']['archive']
        self.binary=Path(current['binary'])

    def verify(self):
        return self.store.prepare(fixtures.LATEST,strict=True)

    def index(self):
        key=(fixtures.LATEST,self.archive.name,self.doc['assets'][0]['digest'],len(self.data))
        payload=self.binary.read_bytes()
        return key,(('wuji.exe',(len(payload),hashlib.sha256(payload).hexdigest())),)

    def test_fixed_cold_index_only_skips_decompression(self):
        key,members=self.index()
        with patch.object(update,'_INDEX_ARCHIVE',key,create=True), \
                patch.object(update,'_INDEX_MEMBERS',members,create=True), \
                patch.object(update.zipfile,'ZipFile',side_effect=AssertionError('inflated fixed archive')), \
                patch.object(update,'_hash',wraps=update._hash) as digest:
            for _ in range(2):
                update._zip_members.clear()
                self.verify()
                paths=[call.args[0] for call in digest.call_args_list]
                self.assertIn(self.archive,paths)
                self.assertIn(self.binary,paths)
                digest.reset_mock()
            self.archive.write_bytes(self.data[:-1]+bytes([self.data[-1]^1]))
            with self.assertRaises(ReleaseStoreError):self.verify()

    def test_every_part_of_archive_identity_is_required_before_skipping_inflation(self):
        key,_=self.index()
        for index,other in enumerate(('2026.12.21','other.zip','sha256:'+'0'*64,len(self.data)+1)):
            changed=key[:index]+(other,)+key[index+1:]
            update._zip_members.clear()
            with self.subTest(index=index),patch.object(update,'_INDEX_ARCHIVE',changed,create=True), \
                    patch.object(update,'_INDEX_MEMBERS',(),create=True), \
                    patch.object(update.zipfile,'ZipFile',wraps=update.zipfile.ZipFile) as inflate:
                self.verify()
                inflate.assert_called_once()

    def test_fixed_index_rejects_rewritten_payload_and_matching_manifest(self):
        key,members=self.index()
        update._zip_members.clear()
        with patch.object(update,'_INDEX_ARCHIVE',key,create=True), \
                patch.object(update,'_INDEX_MEMBERS',members,create=True), \
                patch.object(update.zipfile,'ZipFile',side_effect=AssertionError('inflated fixed archive')):
            self.check_rewritten_binary()

    def test_warm_strict_launch_skips_inflation_but_rehashes_zip_and_binary(self):
        with patch.object(update.zipfile,'ZipFile',side_effect=AssertionError('unnecessary inflation')), \
                patch.object(update,'_hash',wraps=update._hash) as digest:
            for _ in range(2):
                self.verify()
                paths=[call.args[0] for call in digest.call_args_list]
                self.assertIn(self.archive,paths)
                self.assertIn(self.binary,paths)
                digest.reset_mock()
        self.archive.write_bytes(self.data[:-1]+bytes([self.data[-1]^1]))
        with self.assertRaises(ReleaseStoreError):self.verify()

    def test_warm_index_refuses_rewritten_binary_even_with_matching_manifest(self):
        self.check_rewritten_binary()

    def check_rewritten_binary(self):
        self.binary.write_bytes(b'!'*self.binary.stat().st_size)
        path=self.folder/'manifest.json'
        manifest=json.loads(path.read_bytes())
        manifest['binary_sha256']=hashlib.sha256(self.binary.read_bytes()).hexdigest()
        for row in manifest['files']:
            if row['path'].endswith('wuji.exe'):row['sha256']=manifest['binary_sha256']
        path.write_text(json.dumps(manifest),encoding='utf8')
        with self.assertRaises(ReleaseStoreError):self.verify()

    def test_archive_replacement_between_hash_and_open_cannot_seed_index(self):
        update._zip_members.clear()
        original=update._hash
        def replace(path):
            result=original(path)
            if path==self.archive:path.write_bytes(self.data[:-1]+bytes([self.data[-1]^1]))
            return result
        with patch.object(update,'_hash',side_effect=replace):
            with self.assertRaises(ReleaseStoreError):self.verify()
        self.assertFalse(update._zip_members)

    def test_oversize_archives_still_verified_without_snapshot(self):
        update._zip_members.clear()
        with patch.object(update,'_SNAPSHOT_LIMIT',1):self.verify()
        self.assertFalse(update._zip_members)
