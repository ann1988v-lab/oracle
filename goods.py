"""Private downloadable goods, stored outside Git and retained in DATA_DIR."""
import hashlib
import base64
import binascii
import json
import logging
import os
from pathlib import Path
import shutil
import uuid

from aiogram.types import FSInputFile

BASE_DIR = Path(__file__).resolve().parent
MAX_DOCUMENT_BYTES = 49 * 1024 * 1024
log = logging.getLogger(__name__)


def load_manifest(path, repair=False):
    """An incomplete asset upload must not prevent the bot/payment server starting."""
    if not path.exists():
        return None
    try:
        raw = path.read_bytes()
        encoded = False
        try:
            manifest = json.loads(raw.decode('utf-8-sig'))
        except (UnicodeError, ValueError):
            # Some file-manager upload paths save Base64 text instead of decoding it.
            decoded = base64.b64decode(b''.join(raw.split()), validate=True)
            manifest = json.loads(decoded.decode('utf-8-sig'))
            encoded = True
        if not isinstance(manifest, dict):
            raise ValueError('catalog root must be an object')
        if not isinstance(manifest.get('products'), list) or not isinstance(manifest.get('deliveries'), dict):
            raise ValueError('catalog must contain products and deliveries')
        if type(manifest.get('version', 0)) is not int or manifest.get('version', 0) < 0:
            raise ValueError('catalog version must be a nonnegative integer')
        seen = set()
        for product in manifest['products']:
            if not isinstance(product, dict):
                raise ValueError('product must be an object')
            for key in ('sku', 'category', 'name', 'description'):
                if not isinstance(product.get(key), str):
                    raise ValueError('missing or invalid product field: ' + key)
            if not product['sku'] or product['sku'] in seen:
                raise ValueError('empty or duplicate SKU')
            seen.add(product['sku'])
            if product['category'] not in {'detective','witcher','dnd_books','dnd_starter','models','originals'}:
                raise ValueError('unknown product category')
            price = product.get('price')
            if type(price) is not int or not 200 <= price <= 2000 or price % 50:
                raise ValueError('invalid product price')
        if encoded and repair:
            backup = path.with_name(path.name + '.base64-' + uuid.uuid4().hex[:12])
            shutil.copyfile(path, backup)
            staging = path.with_name(path.name + '.' + uuid.uuid4().hex + '.installing')
            try:
                staging.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
                os.replace(staging, path)
            finally:
                staging.unlink(missing_ok=True)
            log.warning('Restored Base64-encoded goods catalog: %s', path)
        return manifest
    except (OSError, UnicodeError, ValueError, binascii.Error) as exc:
        log.error('Cannot load goods catalog %s: %s. Restore this file from the private goods archive; existing database is unchanged.', path, exc)
        return None


def atomic_copy(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = destination.with_name(destination.name + '.' + uuid.uuid4().hex + '.installing')
    try:
        shutil.copyfile(source, staging)
        os.replace(staging, destination)
    finally:
        staging.unlink(missing_ok=True)


class GoodsStore:
    def __init__(self, install=False):
        explicit = os.getenv('GOODS_DIR')
        target = Path(explicit) if explicit else Path(os.getenv('DATA_DIR', str(BASE_DIR))) / 'private_goods'
        bundle = BASE_DIR / 'private_goods'
        current = load_manifest(target / 'catalog.json', repair=install)
        separate_bundle = not explicit and bundle.exists() and target.resolve() != bundle.resolve()
        bundled = load_manifest(bundle / 'catalog.json') if separate_bundle else None
        if separate_bundle and bundled is not None:
            if install:
                for source in bundle.rglob('*'):
                    if not source.is_file() or source == bundle / 'catalog.json':
                        continue
                    destination = target / source.relative_to(bundle)
                    if destination.exists() and destination.stat().st_size == source.stat().st_size:
                        continue
                    atomic_copy(source, destination)
                if current is None or bundled.get('version', 0) > current.get('version', 0):
                    destination = target / 'catalog.json'
                    if destination.exists() and current is None:
                        backup = destination.with_name('catalog.json.broken-' + uuid.uuid4().hex[:12])
                        shutil.copyfile(destination, backup)
                    # Publish the manifest only AFTER the asset copies have completed.
                    atomic_copy(bundle / 'catalog.json', destination)
                    current = bundled
            elif current is None:
                target, current = bundle, bundled
        self.root = target.resolve()
        self.manifest = current if current is not None else {'products': [], 'deliveries': {}}
        if install:
            self.repair_uploaded_files()

    def repair_uploaded_files(self):
        """Repair flattened/Base64 uploads only when they match the expected SHA-256."""
        visited = set()
        for delivery in self.manifest.get('deliveries', {}).values():
            if not isinstance(delivery, dict) or not isinstance(delivery.get('files', []), list):
                continue
            for item in delivery.get('files', []):
                try:
                    destination = self.path(item['path'])
                    expected_size, expected_hash = item['size'], item['sha256']
                    if type(expected_size) is not int or not 0 < expected_size <= MAX_DOCUMENT_BYTES:
                        continue
                    if destination in visited:
                        continue
                    visited.add(destination)
                    if destination.is_file() and destination.stat().st_size == expected_size:
                        continue
                    for candidate in dict.fromkeys((destination, self.root / destination.name)):
                        if not candidate.is_file():
                            continue
                        if candidate.stat().st_size == expected_size:
                            with candidate.open('rb') as stream:
                                digest = hashlib.file_digest(stream, 'sha256').hexdigest()
                            if digest == expected_hash:
                                atomic_copy(candidate, destination)
                                log.warning('Moved uploaded goods into expected folder: %s', destination.name)
                                break
                        encoded_size = ((expected_size + 2) // 3) * 4
                        if not encoded_size <= candidate.stat().st_size <= encoded_size + max(4096, encoded_size // 20):
                            continue
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        staging = destination.with_name(destination.name + '.' + uuid.uuid4().hex + '.installing')
                        try:
                            digest = hashlib.sha256()
                            written = 0
                            pending = b''
                            with candidate.open('rb') as source, staging.open('wb') as output:
                                while chunk := source.read(1024 * 1024):
                                    pending += b''.join(chunk.split())
                                    count = len(pending) // 4 * 4
                                    if not count:
                                        continue
                                    decoded = base64.b64decode(pending[:count], validate=True)
                                    pending = pending[count:]
                                    written += len(decoded)
                                    if written > expected_size:
                                        raise ValueError('Decoded asset exceeds expected size')
                                    output.write(decoded)
                                    digest.update(decoded)
                            if pending or written != expected_size or digest.hexdigest() != expected_hash:
                                continue
                            if destination.exists():
                                backup = destination.with_name(destination.name + '.base64-' + uuid.uuid4().hex[:12])
                                os.replace(destination, backup)
                            os.replace(staging, destination)
                            log.warning('Restored Base64-uploaded goods file: %s', destination.name)
                            break
                        except (OSError, ValueError, binascii.Error):
                            continue
                        finally:
                            staging.unlink(missing_ok=True)
                except (KeyError, TypeError, ValueError, OSError):
                    log.warning('Could not restore a goods file; re-upload from the original private goods archive')

    def path(self, relative):
        path = (self.root / relative).resolve()
        if not path.is_relative_to(self.root) or path == self.root:
            raise ValueError('Asset path escapes private goods directory')
        return path

    def delivery(self, sku):
        return self.manifest.get('deliveries', {}).get(sku)

    def ready(self, sku, verify_hash=False):
        delivery = self.delivery(sku)
        if not isinstance(delivery, dict):
            return False
        if delivery.get('text'):
            return isinstance(delivery['text'], str) and len(delivery['text']) <= 2000
        files = delivery.get('files', [])
        if not files:
            return False
        try:
            for item in files:
                path = self.path(item['path'])
                if not path.is_file() or path.stat().st_size != item['size'] or path.stat().st_size > MAX_DOCUMENT_BYTES:
                    return False
                if verify_hash and hashlib.sha256(path.read_bytes()).hexdigest() != item['sha256']:
                    return False
        except (KeyError, TypeError, ValueError, OSError):
            return False
        return True

    async def send(self, message, sku):
        if not self.ready(sku):
            raise FileNotFoundError('Goods unavailable')
        delivery = self.delivery(sku)
        if delivery.get('text'):
            from html import escape
            await message.answer(escape(delivery['text']))
            return
        for item in delivery['files']:
            await message.answer_document(FSInputFile(self.path(item['path']), filename=item['name']), caption='📦 Ваш цифровой товар')
