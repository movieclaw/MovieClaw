"""下载海报，按原图比例分档，再比较有效像素。"""

import asyncio
import logging
from io import BytesIO

import httpx
from PIL import Image, ImageOps

PORTRAIT_RATIO = 1.15
POSTER_MAX_BYTES = 12 * 1024 * 1024
POSTER_MIN_SHORT_EDGE = 120
POSTER_TIMEOUT = 20.0

logger = logging.getLogger(__name__)


async def download_poster(client, url: str, *, limit: int = POSTER_MAX_BYTES) -> bytes | None:
    """下载标准图片，失败、超限或格式不符时返回 None。"""
    url = str(url or "").strip()
    if client is None or not url.lower().startswith(("http://", "https://")):
        return None
    body = bytearray()
    try:
        async with client.stream(
            "GET", url, timeout=POSTER_TIMEOUT, follow_redirects=True
        ) as response:
            if response.status_code >= 400:
                logger.warning("封面下载失败（HTTP %s）：%s", response.status_code, url)
                return None
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) > limit:
                    logger.warning("封面超过 %d 字节，跳过：%s", limit, url)
                    return None
    except asyncio.TimeoutError:
        logger.warning("封面下载超时（%.0f 秒）：%s", POSTER_TIMEOUT, url)
        return None
    except httpx.HTTPError as exc:
        logger.warning("封面下载失败：%s（%s）", type(exc).__name__, url)
        return None
    if not body:
        return None
    data = bytes(body)
    # 图床偶尔回 HTML / 占位页：认不出图片头就当没拿到，往后备退
    if not is_image(data):
        logger.warning("封面不是图片，跳过：%s", url)
        return None
    return data


async def select_poster(client, urls: list[str]) -> bytes | None:
    """保留用户提供的电影或剧集海报原图，优先竖版和较高分辨率。"""
    best = None
    best_score = (False, 0)
    for url in dict.fromkeys(urls):
        data = await download_poster(client, url)
        if data is None:
            continue
        try:
            with Image.open(BytesIO(data)) as source:
                image = ImageOps.exif_transpose(source)
                width, height = image.size
        except (OSError, ValueError, Image.DecompressionBombError):
            logger.warning("封面无法解码，跳过：%s", url)
            continue
        score = (height >= width * PORTRAIT_RATIO, width * height)
        if min(width, height) >= POSTER_MIN_SHORT_EDGE and score > best_score:
            best, best_score = data, score
    return best


def is_image(data: bytes) -> bool:
    """是不是常见图片格式（JPEG / PNG / GIF / WebP / BMP）。"""
    head = bytes(data[:12])
    return (
        head[:2] == b"\xff\xd8"
        or head[:8] == b"\x89PNG\r\n\x1a\n"
        or head[:6] in (b"GIF87a", b"GIF89a")
        or (head[:4] == b"RIFF" and head[8:12] == b"WEBP")
        or head[:2] == b"BM"
    )
