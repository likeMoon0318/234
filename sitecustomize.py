# ruyijs macOS workaround: the Necko helper calls
# zstandard.ZstdDecompressor().decompress(payload) for zstd-encoded responses,
# which fails when the zstd frame has no content size ("could not determine
# content size in frame header"). Fall back to streaming decompression.
try:
    import zstandard
    if not getattr(zstandard.ZstdDecompressor, "_ruyijs_stream_zstd", False):
        _orig_decompress = zstandard.ZstdDecompressor.decompress
        def _decompress(self, data, *args, **kwargs):
            try:
                return _orig_decompress(self, data, *args, **kwargs)
            except zstandard.ZstdError as error:
                if "could not determine content size" not in str(error):
                    raise
                return self.decompressobj().decompress(data)
        zstandard.ZstdDecompressor.decompress = _decompress
        zstandard.ZstdDecompressor._ruyijs_stream_zstd = True
except Exception:
    pass
