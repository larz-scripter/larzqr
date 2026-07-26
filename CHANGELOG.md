# Changelog

## 0.1.0
First release. Pure Python, zero dependencies.
- QR code generation, byte mode, EC levels L/M/Q/H, versions 1-10.
- Real Reed-Solomon error correction over GF(256) (primitive poly 0x11d),
  verified against the QR standard's v1-M "HELLO WORLD" codeword vector.
- Finder / separator / timing / alignment patterns, dark module, BCH-coded
  format and version information (matched to the published constants).
- All eight data masks with penalty-score selection (the four standard rules).
- Output as terminal text (block chars), SVG string/file, and raw 0/1 matrix.
- 29 tests incl. RS known-answer, format-info constants, structural invariants.
