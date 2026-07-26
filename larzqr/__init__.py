"""larzqr - QR code generation from scratch (Reed-Solomon ECC + masking)."""

from larzqr.qr import (
    QR, QRError, format_info, version_info,
    _gf_mul, _rs_generator, _rs_encode,
)

__version__ = "0.1.0"
__all__ = ["QR", "QRError", "format_info", "version_info"]
