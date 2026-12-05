"""Private downloadable goods, stored outside Git and retained in DATA_DIR."""
import hashlib
import json
import os
from pathlib import Path
import shutil

from aiogram.types import FSInputFile

BASE_DIR = Path(__file__).resolve().parent
MAX_DOCUMENT_BYTES = 49 * 1024 * 1024


class GoodsStore:
    def __init__(self, install=False):
        explicit = os.getenv('GOODS_DIR')
        target = Path(explicit) if explicit else Path(os.getenv('DATA_DIR', str(BASE_DIR))) / 'private_goods'
        bundle = BASE_DIR / 'private_goods'
        if not explicit and bundle.exists() and target.resolve() != bundle.resolve():
            if install:
                target.mkdir(parents=True, exist_ok=True)
                for source in bundle.rglob('*'):
                    if not source.is_file():
                        continue
                    destination = target / source.relative_to(bundle)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    if source.name == 'catalog.json' and destination.exists():
                        current_version = json.loads(destination.read_text(encoding='utf-8')).get('version', 0)
                        bundle_version = json.loads(source.read_text(encoding='utf-8')).get('version', 0)
                        if current_version >= bundle_version:
                            continue
                    # Original filenames are immutable. Update the versioned manifest atomically.
                    if destination.exists() and source.name != 'catalog.json' and destination.stat().st_size == source.stat().st_size:
                        continue
                    staging = destination.with_name(destination.name + '.installing')
                    shutil.copyfile(source, staging)
                    os.replace(staging, destination)
            else:
                target = bundle if not (target / 'catalog.json').exists() else target
        self.root = target.resolve()
        manifest = self.root / 'catalog.json'
        self.manifest = json.loads(manifest.read_text(encoding='utf-8')) if manifest.exists() else {'products': [], 'deliveries': {}}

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
        for item in files:
            path = self.path(item['path'])
            if not path.is_file() or path.stat().st_size != item['size'] or path.stat().st_size > MAX_DOCUMENT_BYTES:
                return False
            if verify_hash and hashlib.sha256(path.read_bytes()).hexdigest() != item['sha256']:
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
