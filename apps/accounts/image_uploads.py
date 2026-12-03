"""Normalize untrusted raster images, bound decoded size and strip metadata."""
from io import BytesIO
from PIL import Image, ImageOps, UnidentifiedImageError
from django.core.exceptions import ValidationError

def normalized_jpeg(upload, *, max_bytes=5*1024*1024, max_px=1600):
    if not upload or upload.size > max_bytes:
        raise ValidationError('Each image must be 5 MB or less.')
    try:
        upload.seek(0)
        with Image.open(BytesIO(upload.read(max_bytes+1))) as im:
            if im.format not in {'JPEG','PNG','WEBP'} or im.width * im.height > 20_000_000:
                raise ValidationError('Choose a JPG, PNG or WEBP image under 20 megapixels.')
            im = ImageOps.exif_transpose(im)
            im.thumbnail((max_px,max_px))
            out = BytesIO()
            im.convert('RGB').save(out, 'JPEG', quality=85, optimize=True)
            return out.getvalue()
    except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
        raise ValidationError('Invalid or unsupported image.') from exc
