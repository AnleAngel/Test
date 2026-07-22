"""Compatibility shim for fast-langdetect 1.x vs split-lang 2.0.x.

Background:
    The bundled GPT-SoVITS portable Python ships:
      * fast-langdetect 1.0.1   (new API: detect(text, *, model, k, threshold, config))
      * split-lang      2.0.6   (old API: detect(text, low_memory=...) -> Dict;
                                          detect_multilingual(text, low_memory=, k=, threshold=))

    split-lang 2.0.6 calls fast_langdetect.detect(..., low_memory=False) and
    fast_langdetect.detect_multilingual(...), both of which break on 1.0.1:

        TypeError: detect() got an unexpected keyword argument 'low_memory'
        AttributeError: module 'fast_langdetect' has no attribute 'detect_multilingual'

This module installs the missing old API on the live `fast_langdetect` module
object, BEFORE any GPT-SoVITS module imports split_lang. Once installed,
split_lang 2.0.6 transparently works against fast_langdetect 1.0.1.

Activation:
    tts_service/server.py imports this module at the very top, BEFORE
    `from GPT_SoVITS.TTS_infer_pack.TTS import ...`. Do NOT remove this
    import; if you do, POST /tts will start returning 500 with the
    "low_memory" TypeError again.

Mapping summary:
    fast_langdetect.detect(text, low_memory=...) [old]
        -> drops low_memory, calls fast_langdetect.detect(text, ...) [new],
           wraps the returned List[Dict] in a single Dict (the top result).

    fast_langdetect.detect_multilingual(text, low_memory=..., k=..., threshold=...)
        -> uses fast_langdetect.LangDetector(model=..., config=...).detect(text, k=, threshold=).
"""

from __future__ import annotations

import logging
from typing import Any, List

LOGGER = logging.getLogger("tts_service.shim")

_PATCHED = False


def _compat_detect(text: str, *args: Any, **kwargs: Any) -> Any:
    kwargs.pop("low_memory", None)
    detect = _ORIG_DETECT
    supported = {"model", "k", "threshold", "config"}
    filtered = {k_: v for k_, v in kwargs.items() if k_ in supported}
    result = detect(text, **filtered)
    if isinstance(result, list):
        return result[0] if result else {"lang": "unk", "score": 0.0}
    return result


def _compat_detect_multilingual(text: str, *args: Any, **kwargs: Any) -> List[Any]:
    kwargs.pop("low_memory", None)
    k = kwargs.pop("k", 1)
    threshold = kwargs.pop("threshold", 0.0)
    model = kwargs.pop("model", None)
    config = kwargs.pop("config", None)
    if model is not None and config is None:
        config = fast_langdetect.LangDetectConfig(model=model)
    detector = fast_langdetect.LangDetector(config=config)
    return detector.detect(text, k=k, threshold=threshold)


def install() -> bool:
    """Idempotently patch fast_langdetect. Returns True if a patch was applied."""
    global _PATCHED, _ORIG_DETECT, fast_langdetect

    import fast_langdetect

    if _PATCHED:
        return False

    if not hasattr(fast_langdetect, "detect"):
        raise RuntimeError(
            "fast_langdetect.detect not found - is fast-langdetect installed?"
        )

    _ORIG_DETECT = fast_langdetect.detect
    fast_langdetect.detect = _compat_detect

    if not hasattr(fast_langdetect, "detect_multilingual"):
        fast_langdetect.detect_multilingual = _compat_detect_multilingual

    _PATCHED = True
    LOGGER.info(
        "fast_langdetect compatibility shim installed "
        "(fast_langdetect=%s)",
        getattr(fast_langdetect, "__version__", "unknown"),
    )
    return True


# Install on import so server.py only needs `import _shim_fast_langdetect`.
try:
    install()
except Exception as e:  # pragma: no cover
    LOGGER.warning("fast_langdetect shim install failed: %s", e)