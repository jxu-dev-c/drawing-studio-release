"""Optional ComfyUI node for the bundled MOSS SFT graph on a Colab T4.

On SM75 the 8192-wide SiTU + ConvRot path exceeds comfy-kitchen's
shared-memory budget. Fuse just the elementwise fallback. Leave the
rotation, quantization, attention and matrix products to the CUDA backend.
"""
import logging

_BACKEND = "drawing_studio_moss_t4"
_LOG = logging.getLogger(__name__)

# Preserve the FP32 scalar-reciprocal multiplies used by PyTorch division.
# In particular, replacing h * 0.04f with h / 25.0f changes rounding.
_SITU = """
template <typename T> T studio_situ(T h, T g) {
    return (4.0f * tanhf(g * 0.25f) * (1.0f / (1.0f + expf(-g))))
           * (25.0f * tanhf(h * 0.04f));
}
"""


class _MossLinear:
    def __init__(self, cuda, fuse, torch):
        self.cuda = cuda
        self.fuse = fuse
        self.torch = torch
        self.verified = None

    def int8_linear(self, x, input_act=None, **kwargs):
        if (input_act != "situ" or x.dtype != self.torch.float32 or x.shape[-1] != 16384
                or not kwargs.get("convrot") or kwargs.get("convrot_groupsize") != 256
                or self.verified is False):
            return self.cuda(x=x, input_act=input_act, **kwargs)

        # Check the installed CUDA implementation on the first real activation.
        # A missing compiler or a different rounding path keeps the native result.
        if self.verified is None:
            reference = self.cuda(x=x, input_act=input_act, **kwargs)
            try:
                fused = self.fuse(*x.chunk(2, dim=-1))
                actual = self.cuda(x=fused, input_act=None, **kwargs)
                self.verified = self.torch.equal(reference, actual)
            except RuntimeError:
                self.verified = False
            _LOG.info("Drawing Studio MOSS T4 SiTU verified=%s", self.verified)
            return reference
        return self.cuda(x=self.fuse(*x.chunk(2, dim=-1)), input_act=None, **kwargs)


class DrawingStudioMossT4:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"model": ("MODEL",)}}

    RETURN_TYPES = ("MODEL",)
    FUNCTION = "patch"
    CATEGORY = "Drawing Studio"

    def patch(self, model):
        try:
            import torch
            from torch.cuda.jiterator import _create_jit_fn
            from comfy.patcher_extension import WrappersMP
            from comfy_kitchen import registry

            if (not torch.cuda.is_available() or torch.cuda.get_device_capability() != (7, 5)
                    or not registry.is_available("cuda")):
                return (model,)
            if not registry.is_available(_BACKEND):
                constraints = registry.get_constraints("cuda", "int8_linear")
                if constraints is None:
                    return (model,)
                cuda = registry.get_implementation("int8_linear", backend="cuda")
                impl = _MossLinear(cuda, _create_jit_fn(_SITU), torch)
                registry.register(_BACKEND, impl, {"int8_linear": constraints})

            def sample(executor, *args, **kwargs):
                # Thread-local override restored by comfy-kitchen even on cancellation.
                with registry.use_backend(_BACKEND):
                    return executor(*args, **kwargs)

            patched = model.clone()
            patched.add_wrapper(WrappersMP.SAMPLER_SAMPLE, sample)
            return (patched,)
        except (ImportError, AttributeError, TypeError, RuntimeError):
            _LOG.warning("MOSS T4 kernel unavailable, using native ComfyUI operations", exc_info=True)
            return (model,)


NODE_CLASS_MAPPINGS = {"DrawingStudioMossT4": DrawingStudioMossT4}
