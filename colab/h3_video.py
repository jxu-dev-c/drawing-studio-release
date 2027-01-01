"""ComfyUI node for H3 exports. Keep only native frames and one output frame in memory."""

from fractions import Fraction

SHORT_FRAMES = (30, 60)
LONG_FRAMES = tuple(24 * seconds for seconds in (5, 8, 10, 12, 15))
EXPORT_FRAMES = SHORT_FRAMES + LONG_FRAMES


def output_size(width, height, resolution):
    """H3 rounds native sizes to 32. Restore standard 16:9 exports without stretching."""
    if not resolution:
        return width, height
    short, long = sorted((width, height))
    ratio = long / short
    if abs(ratio * 9 / 16 - 1) <= 0.03:
        ratio = 16 / 9
    size = resolution, 2 * int(resolution * ratio / 2 + 0.5)
    return size if width < height else size[::-1]


def trim_components(native, frames):
    """Keep the requested leading frames and the same interval of audio."""
    if native.frame_rate != 24 or frames not in EXPORT_FRAMES or len(native.images) < frames:
        raise ValueError("H3 requires a supported frame count and a sufficiently long 24 fps source")
    audio = native.audio
    if audio is not None:
        samples = round(frames * audio["sample_rate"] / 24)
        audio = {**audio, "waveform": audio["waveform"][..., :samples]}
    return native.images[:frames], audio


def _fit(image, height, width):
    import torch.nn.functional as F

    h, w = image.shape[2:]
    crop_h, crop_w = min(h, round(w * height / width)), min(w, round(h * width / height))
    top, left = (h - crop_h) // 2, (w - crop_w) // 2
    crop = image[:, :, top:top + crop_h, left:left + crop_w]
    return F.interpolate(crop.float(), (height, width), mode="bicubic", align_corners=False,
                         antialias=crop_h > height or crop_w > width)


class _Frames:
    """The native VideoFromComponents encoder reads shape, then iterates frames."""

    def __init__(self, images, resolution, upscaler):
        self.images, self.upscaler = images, upscaler
        w, h = output_size(images.shape[2], images.shape[1], resolution)
        self.shape = (len(images), h, w, 3)

    def __iter__(self):
        import torch
        import comfy.model_management as mm
        import comfy.utils

        count, height, width, _ = self.shape
        device = mm.get_torch_device()
        pixels = self.images.shape[1] * self.images.shape[2]
        mm.load_models_gpu([self.upscaler.patcher], memory_required=max(2 << 30, pixels * 4096),
                           force_full_load=True)
        progress = comfy.utils.ProgressBar(count)
        with torch.inference_mode():
            for image in self.images:
                mm.throw_exception_if_processing_interrupted()
                frame = image[..., :3].movedim(-1, 0).unsqueeze(0).to(device)
                with torch.autocast("cuda", dtype=torch.float16,
                                    enabled=device.type == "cuda" and self.upscaler.supports_half):
                    frame = self.upscaler(frame.float())
                frame = _fit(frame, height, width)
                yield frame[0].movedim(0, -1).clamp(0, 1)
                progress.update(1)


class DrawingStudioH3Video:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {"video": ("VIDEO",), "frames": (list(EXPORT_FRAMES),), "resolution": ([0, 1080, 2160],)},
            "optional": {"upscale_model": ("UPSCALE_MODEL",)},
        }

    RETURN_TYPES = ("VIDEO",)
    FUNCTION = "prepare"
    CATEGORY = "Drawing Studio"

    def prepare(self, video, frames, resolution, upscale_model=None):
        from comfy_api.latest import InputImpl, Types

        images, audio = trim_components(video.get_components(), frames)
        if resolution:
            if upscale_model is None:
                raise ValueError("Missing H3 upscale model")
            images = _Frames(images, resolution, upscale_model)

        class Export(InputImpl.VideoFromComponents):
            def save_to(self, *args, **kwargs):
                kwargs.setdefault("preset", "veryfast")
                return super().save_to(*args, **kwargs)

        return (Export(Types.VideoComponents(images=images, audio=audio, frame_rate=Fraction(24))),)


NODE_CLASS_MAPPINGS = {"DrawingStudioH3Video": DrawingStudioH3Video}
