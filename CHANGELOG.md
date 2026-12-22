# Changelog

Changes to Satellite TX. The rest of this repository is PortaPack Mayhem; its history is in
the [upstream project](https://github.com/portapack-mayhem/mayhem-firmware).

## Unreleased

In progress:

- Continuous TX: sends frames back to back until Stop, up to 15 min, in the `CUSTOM` region only
- Doppler that follows a LEO pass curve in continuous mode
- Missing space between a label and its value on the main screen (`ShapeRRC 0.35`)

## v2.0.1 - 2026-12-21

### Fixed

- Arrow keys now reach every field on the main screen. Mayhem's focus search preferred the
  wide buttons, so Down skipped Mod, Bitrate, Frame, Payload, Repeat, Gain and RF amp.

### Added

- The encoder on the Frame button steps the Data frame profile. Select still opens the Data
  frame screen.
- README: photos, a short intro and a map of the code.

## v2.0 - 2026-12-21

### Added

- Separate fields for modulation, bit rate, pulse shape, framing and coding. 14 presets fill
  them in at once.
- Modulations: DBPSK, DQPSK, 8PSK, 16APSK, 16QAM, PCM/PM and PCM/PSK/PM, on top of the v1
  set.
- RRC 0.35 and Gaussian BT 0.5 pulse shaping.
- CCSDS TM framing with ASM, randomizer, Reed-Solomon (255,223) and convolutional coding
  (K=7, r=1/2). PRBS-9/15/23 for BER tests. NRZ-M and Bi-phase-L line codes.
- Data frame screen: bit errors on the channel bits, preamble, sync word, CRC (including a
  wrong one), polarity, bit order, header fields, and 10 damage profiles plus LEO Doppler.
  Each setting is coloured by how far it is from a standard frame. Broken settings are
  never saved.
- Doppler offset and drift for the FSK family and PM. The region check covers the whole
  frequency walk.
- Rate caps per modulation, so the M4 stays at about 80 % load or less.

### Changed

- `CUSTOM` is the default region. The RF amp can only be switched on in `CUSTOM`.
- "Rate" is now "Bitrate", the channel bit rate on air.
- Old settings files load: removed options fall back to the nearest one or to the first
  preset.

### Removed

- The `CABLE` region.
- To fit the 40 kB app region: 32APSK, pi/4-DQPSK, 4FSK, AX100 and CCSDS TC framing,
  RRC 0.2 and 0.5, Gaussian BT 0.3, Doppler on CW, several frames per burst.

## v1.0 - 2026-12-20

### Added

- First version: FSK, MSK, GFSK, GMSK, AFSK, BPSK, QPSK, OQPSK, Morse and a plain carrier,
  sent as AX.25 UI frames from typed text or a file.
- Region presets with frequency, gain, duty cycle and burst limits, and a list of protected
  bands refused in every region.
