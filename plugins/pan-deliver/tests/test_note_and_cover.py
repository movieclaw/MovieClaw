from io import BytesIO
from xml.etree.ElementTree import fromstring

import httpx
import pytest
from PIL import Image
from pydantic import ValidationError

from pan_deliver.cover import select_poster
from pan_deliver.media_library import build_nfo
from pan_deliver.note import DeliveryNote

NOTE = {
    "link": "magnet:?xt=urn:btih:" + "A" * 40,
    "title": "A & B <纪录片>",
    "directory_name": "A & B (2024)",
    "year": 2024,
}


@pytest.mark.parametrize("invalid", [
    {"link": "https://example.com/file"},
    {"link": "magnet:?xt=urn:btih:abcd"},
    {"link": "ed2k://|file|title.mkv|0|" + "a" * 32 + "|/"},
    {"directory_name": "../other"},
    {"directory_name": "one%2Ftwo"},
    {"target_directory_id": "-1"},
    {"tmdb_id": 0},
    {"tmdb_id": 42, "meta": {"plot": "mixed"}},
    {"poster_url": "ftp://example.com/poster"},
    {"poster_url": "https://user:secret@example.com/poster"},
    {"meta": {"unsupported": "unknown"}},
    {"season": -1},
    {"season": 100},
    {"media_type": "movie", "season": 1},
    {"episode": 0},
    {"media_type": "movie", "episode": 1},
    {"revision": 0},
    {"library_id": 0},
    {"unknown_extra_field": 1},
])
def test_invalid_note(invalid):
    with pytest.raises(ValidationError):
        DeliveryNote.model_validate(NOTE | invalid)


def test_minimal_tmdb_nfo():
    root = fromstring(build_nfo(DeliveryNote.model_validate(NOTE | {"tmdb_id": 42})))
    assert root.findtext("title") == NOTE["title"]
    assert root.findtext("year") == "2024"
    assert root.findtext("tmdbid") == "42"
    assert root.findtext("uniqueid[@type='tmdb']") == "42"


def test_free_metadata_nfo():
    meta = {"actors": ["检验 & 校验", "检验 & 校验"], "plot": "a < b & c", "genres": ["纪录片"]}
    root = fromstring(build_nfo(DeliveryNote.model_validate(NOTE | {"meta": meta})))
    assert root.findtext("plot") == meta["plot"]
    assert root.findtext("genre") == "纪录片"
    assert [actor.text for actor in root.findall("actor/name")] == ["检验 & 校验"]


async def test_poster_prefers_effective_crop_and_rejects_small_images():
    def respond(request):
        sizes = {"/wide": (2000, 300), "/portrait": (300, 450), "/small": (800, 119)}
        image = Image.new("RGB", sizes[request.url.path])
        body = BytesIO()
        image.save(body, "PNG")
        return httpx.Response(200, content=body.getvalue())

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond), base_url="https://img.example") as client:
        assert await select_poster(client, ["https://img.example/small"]) is None
        poster = await select_poster(
            client, ["https://img.example/wide", "https://img.example/portrait"]
        )
    with Image.open(BytesIO(poster)) as image:
        assert image.format == "PNG"
        assert image.size == (300, 450)


async def test_poster_ranks_portraits_and_uses_source_dimensions():
    sizes = {
        "tiny": (119, 200), "minimum": (120, 180), "dmm": (147, 200),
        "usable": (900, 630), "screenshot": (1920, 1080),
    }
    base = "https://img.example/"

    def respond(request):
        body = BytesIO()
        Image.new("RGB", sizes[request.url.path[1:]]).save(body, "PNG")
        return httpx.Response(200, content=body.getvalue())

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        assert await select_poster(client, [base + "tiny"]) is None
        for candidates, size in (
            (["minimum"], (120, 180)),
            (["usable", "screenshot", "minimum", "dmm"], (147, 200)),
            (["screenshot", "usable"], (1920, 1080)),
        ):
            poster = await select_poster(client, [base + name for name in candidates])
            with Image.open(BytesIO(poster)) as selected:
                assert selected.size == size


@pytest.mark.parametrize(("image_size", "expected_size"), [
    ((800, 400), (800, 400)),
    ((1920, 1080), (1920, 1080)),
])
async def test_single_landscape_keeps_full_image(image_size, expected_size):
    width, height = image_size
    image = Image.new("RGB", image_size, "red")
    image.paste("blue", (width // 2, 0, width, height))
    output = BytesIO()
    image.save(output, "PNG")
    transport = httpx.MockTransport(lambda _: httpx.Response(200, content=output.getvalue()))
    async with httpx.AsyncClient(transport=transport) as client:
        poster = await select_poster(client, ["https://img.example/landscape"])
    with Image.open(BytesIO(poster)) as result:
        assert result.size == expected_size
        middle = result.height // 2
        assert result.getpixel((10, middle))[0] > 240
        assert result.getpixel((width - 10, middle))[2] > 240
        assert poster == output.getvalue()


async def test_nonstandard_portrait_preserves_source_bytes():
    image = Image.new("RGB", (240, 300), "green")
    image.paste("red", (0, 0, 20, 300))
    image.paste("blue", (220, 0, 240, 300))
    output = BytesIO()
    image.save(output, "PNG")
    original = output.getvalue()
    transport = httpx.MockTransport(lambda _: httpx.Response(200, content=original))
    async with httpx.AsyncClient(transport=transport) as client:
        poster = await select_poster(client, ["https://img.example/portrait"])
    assert poster == original


def test_default_scan_enabled_and_library_override_optional():
    from pan_deliver.note import DeliveryEventPayload, Settings

    defaults = Settings()
    assert defaults.scan_after_delivery and defaults.library_id is None
    assert defaults.skip_if_in_library is True
    assert defaults.rename_to_episode_format is True
    assert defaults.scan_retry_attempts == 3
    assert defaults.cleanup_stale_staging is True
    assert defaults.staging_retention_minutes == 60
    assert defaults.subscribe_events == ["mikan-subscribe.deliver-requested"]
    assert not Settings(scan_after_delivery=False, library_id=9).scan_after_delivery
    assert DeliveryNote.model_fields["media_type"].default == "auto"
    assert DeliveryNote.model_fields["season"].default is None
    assert DeliveryNote.model_fields["episode"].default is None
    assert DeliveryNote.model_fields["revision"].default is None
    assert DeliveryNote.model_fields["library_id"].default is None

    note = DeliveryNote.model_validate(
        NOTE | {"media_type": "tv", "season": 0, "episode": 3, "revision": 2, "library_id": 12}
    )
    assert note.season == 0 and note.episode == 3 and note.revision == 2 and note.library_id == 12
    event_payload = DeliveryEventPayload.model_validate(note.model_dump(mode="json"))
    assert event_payload.season == 0 and event_payload.episode == 3 and event_payload.library_id == 12
    with pytest.raises(ValidationError):
        Settings(subscribe_events=["invalid-no-dot"])
