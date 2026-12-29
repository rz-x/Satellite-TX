# Changelog

Changes to Satellite TX. The rest of this repository is PortaPack Mayhem; its history is in
the [upstream project](https://github.com/portapack-mayhem/mayhem-firmware).

## v2.5.2 - 2026-12-29

Asked for in the review of the Mayhem pull request.

### Changed

- Frequency, gain and RF amp are saved by Mayhem's own settings for transmit apps, not by
  the app. Set them once after the update: the old values are not read.
- The first start is at 35 dB gain (16 dB on the Pro), the default of Mayhem, with the RF
  amp off. The first start after the update too. Before, it
  was at 0 dB. Check both before START.

## v2.5.1 - 2026-12-29

Asked for in the review of the Mayhem pull request.

### Changed

- Gain and RF amp are saved, and the app starts with the last values. Before, every start
  was at gain 0 with the RF amp off. The first start still is. Check both before START.

## v2.5.0 - 2026-12-29

Changes asked for in the review of the Mayhem pull request.

### Changed

- The main screen has the standard transmitter bar of Mayhem at the bottom: frequency, step,
  gain, amp and START in one place. The own fields for these and the TX button are gone.
- Frequency, gain and amp now also change during a transmission, as in the other apps. The
  status line shows only the airtime.
- The Doppler button is as wide as the screen and shows the mode.
- Built on upstream `next` at `43d43f55`.
- `tier.txt` is `0`, without `slim`. The app is small enough without it, and the firmware
  has more free flash.

### Removed

- The line `RF AMP ON: use attenuator`. The bar shows high power in colour.

### Verified

On a HackRF One r9 with a PortaPack at 0 dB gain, received with an RTL-SDR and decoded with
RFCore: AX.25 GFSK 9600 G3RUH, GMSK CCSDS at 4800 and QPSK 38k4 CCSDS RS+CC, 10 of 10 frames
each.

## v2.4.0 - 2026-12-29

Changes asked for in the review of the Mayhem pull request.

### Removed

- The regions, with their band, gain, bandwidth and duty-cycle limits, and the list of
  protected bands. The app now transmits on any frequency from 1 MHz to 6 GHz, so the choice
  is yours. RF amp, 47 dB gain and continuous TX are always available.
- The Region line on the main screen, and the `LIMIT` and `BLOCKED` tags next to the
  frequency. The other rows moved up.

The limits of 60 s per burst and 15 minutes in continuous TX stay. Gain still starts at 0,
with the RF amp off.

### Changed

- The filter and constellation tables are part of `proc_satellite_tx.cpp` instead of four
  headers. The signal is the same.

### Verified

On a HackRF One r9 with a PortaPack at 0 dB gain, received with an RTL-SDR and decoded with
RFCore: AX.25 GFSK 9600 G3RUH, GMSK CCSDS at 4800 and QPSK 38k4 CCSDS RS+CC, 10 of 10 frames
each.

## v2.3.3 - 2026-12-28

### Changed

- The menu icon is easier to read: solid solar panels, further away from the body. Nothing
  else in the app changed.

## v2.3.2 - 2026-12-27

### Changed

- New icon in the Transmit menu: a satellite with two solar panels. The old one was hard to
  recognise. Nothing else in the app changed.

## v2.3.1 - 2026-12-27

### Fixed

- The FSK deviation did not follow the bitrate: 9600 to 4800 left it at 2400 Hz. A deviation
  of a quarter of the symbol rate (MSK) now stays a quarter. Any other value stays, unless you
  pass the bitrate where it is a quarter.
- Passing AFSK in the Mod list set the bitrate to 1200 for the next modulation too. The
  bitrate you picked now comes back.

### Verified

On a HackRF One r9 with a PortaPack at 0 dB gain, received with an RTL-SDR and decoded with
RFCore:

- GMSK 9600 CCSDS set to 4800: the screen shows 1200 Hz, about 1160 Hz measured, 10 of 10
  frames.
- AX.25 GFSK 9600 G3RUH and QPSK 38k4 CCSDS RS+CC: 10 of 10 frames each.
- FSK 9600 to BPSK and back over AFSK in the Mod list: the bitrate stays 9600.

## v2.3.0 - 2026-12-27

### Changed

- Built on Mayhem 3.0 (upstream `next` at `4cfa4b06`).
- The baseband message moved from ID 153 to 170, because Mayhem 3.0 uses 153 - 169.
- The app is marked `slim` in `tier.txt`. Without it the new linker rules would put more
  data into the 40 kB the app and its modulator share.
- Version numbers always have three parts now: release, maintenance, fix.

### Fixed

- The TX gain of the last session came back at start, although the safety note says that it
  starts at 0. It is no longer saved.
- Leaving the payload keyboard with Back kept the edited text, but the main screen still
  showed the old text and airtime.

### Verified

On a HackRF One r9 with a PortaPack at 0 dB gain, received with an RTL-SDR. 10 of 10 frames
each:

- AX.25 AFSK 1200 and AX.25 GFSK 9600 G3RUH, decoded with Direwolf (`atest`).
- GMSK 9600 CCSDS, decoded with gr-satellites.
- BPSK 9600 CCSDS TM, checked with a separate script: sync words 2072 bits apart, all CRCs
  right without Reed-Solomon correction.

The code also compiles for the HackRF Pro. It has not been run on one.

## v2.2.1 - 2026-12-27

### Fixed

- The preamble in front of a CCSDS TM frame was a bare carrier on QPSK, OQPSK, 16APSK and
  16QAM: 0x55 is the same symbol again and again there. The default is now 0x33 on 2 bits a
  symbol and 0x0F on 4 (0x33 with Conv), so the receiver gets symbol edges. The Pattern row
  offers both. A pattern set by hand stays.
- `Weak sync` on AX.25 with G3RUH could not be received at all: it sent one flag, and the
  descrambler needs 17 bits before it works. The shortest preamble with G3RUH is now 4
  flags, in the profile and in the Preamble row. Without G3RUH it stays 1.
- Repeats on CCSDS TM (and continuous TX) put the preamble in front of every frame, so the
  sync words came 128 bits too late for a receiver that counts from one to the next. The
  preamble now goes out once and the frames follow back to back, as in CCSDS 131.0-B. The
  airtime, the 60 s cap, the duty cycle and the progress bar count the shorter burst.

### Verified

On a HackRF One r9 with a PortaPack, received with an RTL-SDR. Decoded with RFCore, except
QPSK and OQPSK: those were checked with a separate receiver that knows the sent data.

- `Weak sync` with G3RUH: 10 of 10 frames decoded (v2.2: 0 of 10).
- QPSK 38k4 RS+CC and OQPSK 19k2, Repeat 10: one preamble, then 10 sync words 2072 bits
  apart, all 10 frames right. Symbol errors against the PC reference: 1 of 20912 and 0 of
  10424.
- BPSK 9600 CCSDS, GMSK 9600 CCSDS, AX.25 GFSK 9600 and AX.25 AFSK 1200: 10 of 10 frames each.
- Burst lengths at Repeat 10: OQPSK 1087 ms, QPSK 1090 ms, BPSK 2173 ms, as calculated.
  Continuous TX on CCSDS TM and STOP work.
- Doppler, measured with v2.2 (its code has not changed): a drift of +1000 Hz/s came out as
  +1000.2 Hz/s, offsets were within about 20 Hz and the LEO curve within 21 Hz.
- Not checked on air: 8PSK, 16APSK and 16QAM. The setup screens were checked only in part.

## v2.2 - 2026-12-25

### Added

- Doppler screen, opened by a new Doppler button right of RF amp. Mode: Off, Linear (offset
  and drift) or LEO pass (peak and pass length). The button is green when Doppler goes
  out, yellow when a mode is set but nothing goes out, red when Mode is Off and grey when
  the modulation has no Doppler (the arrows skip it). OK or a tap opens the screen.
- Linear Doppler in continuous TX. The carrier stops at +-50 kHz, in a burst too, and the
  region check covers the whole walk up to that limit.
- New settings key `doppler_mode`. A file without it starts in Linear if it has an offset
  or a drift, else Off.

### Changed

- The Doppler, Drift and Pass rows moved from the Data frame screen to the Doppler screen.
  The Data frame `Defaults`, the profiles and a framing change no longer touch the Doppler.
- LEO pass is chosen in the Mode row and needs Repeat 0, so `CUSTOM`. Otherwise no Doppler
  is sent and the row reads `LEO: Repeat 0` (in `CUSTOM`) or `LEO: CUSTOM only` (other
  regions).
- The Frame button and the Data frame rows show "standard" in white, not grey. The Frame
  button text is dim only when it reads `Data frame: n/a`.
- The Gain row and everything below it moved up one line, into the space of the removed
  payload line.
- Saving the settings at TX start takes less code: a red profile is applied again after
  the write instead of keeping a copy of every row.

### Removed

- The `LEO Doppler` profile. A file saved on it starts on `Standard`.
- The line under the payload that showed the payload size, to make room. A cut payload
  (too long for the frame, a file over 512 bytes, a file picked in Morse) turns the payload
  button yellow; Morse text always goes out whole. A missing file or an empty text still
  refuses TX.

## v2.1.1 - 2026-12-25

### Changed

- The settings are saved at every TX start, once the baseband has taken the setup, and not
  only when you leave the app. Pulling the USB cable or flashing no longer loses the last
  setup. The file is the same as leaving the app would write: red settings and Repeat 0
  are left out, and the running TX keeps them.
- Mayhem's `SettingsManager` has a new `save()`, which writes the file the same way its
  destructor does.

## v2.1 - 2026-12-25

### Added

- Continuous TX: Repeat 0 sends the frame back to back until STOP, for up to 15 minutes, in
  the `CUSTOM` region only. The progress bar shows the time against the cap. The baseband
  stops at 15 minutes on its own.
- In continuous TX, Doppler follows the curve of a LEO pass, 60 - 900 s long (new `Pass`
  row on the Data frame screen). The region check covers the carrier +- the Doppler value.

### Fixed

- Missing space between a label and its value on the main screen (`ShapeRRC 0.35`).
- After STOP, the next TX could be refused for the rest of the planned airtime. A TX that
  ends early is now charged with its real time on air.
- If the baseband refuses a setup, the app stops the radio after 1 s instead of keeping
  it on without a signal until the timeout.

### Changed

- Regions are stored with one band each, which saves 500 bytes. No region limit changed.

### Removed

To make room for continuous TX in the 40 kB app region:

- PCM/PSK/PM (PM on a subcarrier) and its preset. PCM/PM on the carrier stays. A settings
  file with PCM/PSK/PM loads the first preset.
- The presets 8PSK 28k8 raw, 16APSK 38k4 raw and AX.25 BPSK 1200. Their modulations and
  framing stay.
- The elapsed and remaining time text during continuous TX. The progress bar shows it.
- A frame counter that moves in continuous TX. The same frame repeats.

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
