"""Extract thumbnails without opening files in their editor."""

import io
import math
import threading
import zipfile
import zlib
from contextlib import closing

from PIL import Image, ImageOps
import pypdfium2 as pdfium

from blend_thumbnail import blend_thumbnail


RASTER_EXTENSIONS = set(".jpg .jpeg .jfif .png .webp .avif .gif .bmp .dib .tif .tiff .ico .tga .dds .psd .psb .jp2 .j2k".split())
PDF_EXTENSIONS = {".pdf", ".ai", ".eps"}
ARCHIVE_EXTENSIONS = set(".docx .docm .xlsx .xlsm .pptx .pptm .ppsx .odt .ods .odp .kra .ora .pages .numbers .key".split())
SYSTEM_EXTENSIONS = set((
    ".doc .xls .ppt .vsd .vsdx .rtf .txt .md .csv .epub .heic .heif .jxl "
    ".dng .cr2 .cr3 .nef .arw .raf .orf .rw2 .indd .cdr .afdesign .afphoto .xcf "
    ".mp4 .m4v .mov .avi .mkv .wmv .webm .mpeg .mpg .mts .m2ts .mp3 .m4a .flac"
).split())
FILE_EXTENSIONS = RASTER_EXTENSIONS | PDF_EXTENSIONS | ARCHIVE_EXTENSIONS | SYSTEM_EXTENSIONS | {".svg"}
OFFICE_PREVIEWS = ("docProps/thumbnail.jpeg", "docProps/thumbnail.jpg", "docProps/thumbnail.png",
                   "Thumbnails/thumbnail.png", "preview.png", "mergedimage.png", "preview.jpg", "QuickLook/Thumbnail.jpg")
MAX_PREVIEW_BYTES = 8 * 1024 * 1024
PREVIEW_EDGE = 512
PDF_LOCK = threading.Lock()  # PDFium requires serial access.
RASTER_FORMATS = ["JPEG", "PNG", "WEBP", "AVIF", "GIF", "BMP", "DIB", "TIFF", "ICO", "TGA", "DDS", "JPEG2000"]


def _encode(image):
    image.thumbnail((PREVIEW_EDGE, PREVIEW_EDGE), Image.Resampling.LANCZOS)
    output = io.BytesIO()
    image.convert("RGBA" if image.has_transparency_data else "RGB").save(output, "PNG")
    return output.getvalue()


def _image_file(source, formats=None):
    with Image.open(source, formats=formats) as image:
        if image.width * image.height > 32_000_000:
            return None
        image.draft("RGB", (PREVIEW_EDGE, PREVIEW_EDGE))
        return _encode(ImageOps.exif_transpose(image))


def _photoshop(path):
    # Read only the JPEG resource so PSB and large PSD files work without decoding layers.
    with path.open("rb") as file:
        header = file.read(26)
        if len(header) != 26 or header[:6] not in (b"8BPS\0\1", b"8BPS\0\2"):
            return None
        length = int.from_bytes(file.read(4), "big")
        file.seek(length, io.SEEK_CUR)
        end = int.from_bytes(file.read(4), "big") + file.tell()
        for _ in range(4096):
            if file.tell() + 12 > end:
                break
            resource = file.read(7)
            if len(resource) != 7 or resource[:4] != b"8BIM":
                break
            name_length = resource[6]
            file.seek(name_length + (name_length % 2 == 0), io.SEEK_CUR)
            size = int.from_bytes(file.read(4), "big")
            next_resource = file.tell() + size + size % 2
            if next_resource > end:
                break
            if resource[4:6] in (b"\x04\x09", b"\x04\x0c") and 28 < size <= MAX_PREVIEW_BYTES:
                data = file.read(size)
                if data[:4] == b"\0\0\0\1" and data[28:30] == b"\xff\xd8":
                    return _image_file(io.BytesIO(data[28:]), formats=["JPEG"])
            file.seek(next_resource)
    if header[:6] == b"8BPS\0\1":
        return _image_file(path, formats=["PSD"])
    return None


def _pdf(path, illustrator=False):
    with path.open("rb") as file:
        if b"%PDF-" not in file.read(1024):
            return None
    with PDF_LOCK, pdfium.PdfDocument(path) as document:
        if not len(document):
            return None
        with closing(document[0]) as page:
            longest = max(page.get_size())
            if not math.isfinite(longest) or longest <= 0:
                return None
            if illustrator and len(document) == 1:
                with closing(page.get_textpage()) as text_page:
                    text = " ".join(text_page.get_text_bounded().casefold().split())
                if "without pdf content" in text and "pdf compatible file" in text:
                    return None
            with closing(page.render(scale=PREVIEW_EDGE / longest)) as bitmap:
                return _encode(bitmap.to_pil())


def _archive(path):
    with zipfile.ZipFile(path) as archive:
        for name in OFFICE_PREVIEWS:
            try:
                entry = archive.getinfo(name)
                if 0 < entry.file_size <= MAX_PREVIEW_BYTES:
                    return _image_file(io.BytesIO(archive.read(entry)), formats=["PNG", "JPEG"])
            except KeyError:
                continue
    return None


def extract_thumbnail(path):
    extension = path.suffix.lower()
    try:
        if extension == ".blend":
            return blend_thumbnail(path)
        if extension in PDF_EXTENSIONS:
            return _pdf(path, illustrator=extension == ".ai")
        if extension in ARCHIVE_EXTENSIONS:
            return _archive(path)
        if extension in {".psd", ".psb"}:
            return _photoshop(path)
        if extension in RASTER_EXTENSIONS:
            return _image_file(path, formats=RASTER_FORMATS)
    except (OSError, EOFError, ValueError, SyntaxError, KeyError, zlib.error,
            Image.DecompressionBombError, pdfium.PdfiumError, zipfile.BadZipFile):
        return None
    return None
