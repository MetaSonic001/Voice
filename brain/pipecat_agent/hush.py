"""Hush (Weya AI): noise and background-speaker suppression, as a Pipecat input filter (PIPECAT_NOISE_FILTER=hush).

What Hush is (huggingface.co/weya-ai/hush, Apache-2.0): a DeepFilterNet3 model fine-tuned so that a *second voice*
(a TV, people nearby) is suppressed along with noise. 16 kHz only, ~1.8M parameters, 8 MB, causal (no lookahead),
"under 1 ms per 10 ms of audio" on a CPU (the authors' figure, not measured here).

How it runs in production: the authors ship a prebuilt native library ("Weya NC Standalone": weya_nc.dll,
libweya_nc.so) that loads the ONNX bundle and processes 10 ms frames. That library is a binary from a small,
new publisher, so it is NOT downloaded or run by this project: it needs the bank's security review first. Once
approved, point PIPECAT_HUSH_LIB and PIPECAT_HUSH_MODEL at the two files. Until then this filter refuses to start
and says why. The offline quality test (bench/hush_offline.py) runs the published PyTorch checkpoint instead.

The C calls below match the library's header (github.com/pulp-vision/Hush, deployment/include/weya_nc.h): float32
frames in [-1, 1], one call per frame, a session per call. The native source (Rust, on DeepFilterNet's tract runtime)
is in the same repository, so the bank can build the library itself instead of trusting the prebuilt binary.
"""

import ctypes
from pathlib import Path

import numpy as np
from pipecat.audio.filters.base_audio_filter import BaseAudioFilter
from pipecat.frames.frames import FilterControlFrame, FilterEnableFrame


class HushUnavailable(RuntimeError):
    pass


class HushFilter(BaseAudioFilter):
    def __init__(self, lib_path: str, model_path: str, attenuation_db: float = 100.0):
        if not lib_path or not model_path or not Path(lib_path).exists() or not Path(model_path).exists():
            raise HushUnavailable("PIPECAT_NOISE_FILTER=hush needs PIPECAT_HUSH_LIB (the reviewed Weya NC library) and "
                                  "PIPECAT_HUSH_MODEL (the ONNX bundle). See pipecat_agent/hush.py.")
        self._lib = ctypes.CDLL(lib_path)
        self._lib.weya_nc_model_load_from_path.restype = ctypes.c_void_p
        self._lib.weya_nc_session_create.restype = ctypes.c_void_p
        self._lib.weya_nc_model_load_from_path.argtypes = [ctypes.c_char_p]
        self._lib.weya_nc_session_create.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_float]
        self._lib.weya_nc_session_free.argtypes = [ctypes.c_void_p]
        self._lib.weya_nc_get_frame_length.argtypes = [ctypes.c_void_p]
        self._lib.weya_nc_get_frame_length.restype = ctypes.c_size_t
        self._lib.weya_nc_process_frame.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_float),
                                                    ctypes.POINTER(ctypes.c_float)]
        self._lib.weya_nc_process_frame.restype = ctypes.c_float
        self._model = self._lib.weya_nc_model_load_from_path(str(model_path).encode())
        self._attenuation = attenuation_db
        self._session = None
        self._frame = 160
        self._in = np.zeros(0, dtype=np.float32)
        self._enabled = True

    async def start(self, sample_rate: int):
        if sample_rate != 16000:
            raise HushUnavailable("Hush works at 16 kHz only (set the pipeline's input rate to 16000)")
        self._session = self._lib.weya_nc_session_create(self._model, 16000, ctypes.c_float(self._attenuation))
        self._frame = int(self._lib.weya_nc_get_frame_length(self._session))

    async def stop(self):
        if self._session:
            self._lib.weya_nc_session_free(self._session)
        self._session = None

    async def process_frame(self, frame: FilterControlFrame):
        if isinstance(frame, FilterEnableFrame):
            self._enabled = frame.enable

    async def filter(self, audio: bytes) -> bytes:
        if not self._enabled or self._session is None:
            return audio
        self._in = np.concatenate([self._in, np.frombuffer(audio, dtype=np.int16).astype(np.float32) / 32768.0])
        out = []
        while len(self._in) >= self._frame:
            src = np.ascontiguousarray(self._in[: self._frame])
            dst = np.zeros(self._frame, dtype=np.float32)
            self._lib.weya_nc_process_frame(self._session, src.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
                                            dst.ctypes.data_as(ctypes.POINTER(ctypes.c_float)))
            out.append(dst)
            self._in = self._in[self._frame:]
        if not out:
            return b""
        return (np.clip(np.concatenate(out), -1, 1) * 32767).astype(np.int16).tobytes()
