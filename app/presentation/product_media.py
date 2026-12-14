"""公开商品目录的展示媒体；不参与模型输入，也不回写历史商品快照。"""
from functools import lru_cache
import json
from pathlib import Path
from fastapi.responses import JSONResponse

_ASSETS = Path(__file__).parent / 'assets'


@lru_cache(maxsize=1)
def media_manifest():
    reference = json.loads((_ASSETS / 'product-media-v1.json').read_text(encoding='utf-8'))
    learning = json.loads((_ASSETS / 'learning-catalog-media-v1.json').read_text(encoding='utf-8'))
    return {
        'version': f"{reference['version']}+{learning['version']}",
        'kind': reference['kind'],
        'assets': learning['assets'] | reference['assets'],
        'products': learning['products'] | reference['products'],
        'skus': learning['skus'] | reference['skus'],
    }

def register_product_media_routes(api):
    @api.get('/commerce/product-media')
    async def product_media():
        # 不含买家信息和凭据，浏览器可短时缓存；素材 URL 含版本可长期缓存。
        return JSONResponse(media_manifest(), headers={'Cache-Control': 'public, max-age=300'})
