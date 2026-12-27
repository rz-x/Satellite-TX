# Satellite TX

A PortaPack Mayhem app that makes a HackRF One sound like a satellite. It sends short test
bursts with the modulations, framings and codes real satellite links use, so you can check a
receiver, a decoder or a whole analysis chain without waiting for a pass.

Full write-up: [Satellite TX - a satellite modulation tool for HackRF](https://rdnsec.info/projects/satellite-tx/)

Manual: [install, use and decode Satellite TX](https://rdnsec.info/docs/satellite-tx/)

Current version: **v2.3.1**, built on Mayhem 3.0. What changed between versions: [CHANGELOG.md](CHANGELOG.md)

![HackRF with PortaPack running Satellite TX, an RTL-SDR V4 receiving the burst, and SSIFT on the laptop](docs/images/satellite-tx/bench.jpeg)

<p>
  <img src="docs/images/satellite-tx/main-screen.png" alt="Satellite TX main screen" width="240">
  &nbsp;&nbsp;
  <img src="docs/images/satellite-tx/data-frame.png" alt="Data frame screen with the Few bit flips profile" width="240">
  &nbsp;&nbsp;
  <img src="docs/images/satellite-tx/doppler.png" alt="Doppler screen in LEO pass mode" width="240">
</p>

Main screen, Data frame screen and Doppler screen in v2.3.0.

## Why

Satellite TX is not a do-everything signal generator. It does one job: sound like a satellite.
The modulations, the CCSDS and AX.25 framing, the FEC, the Doppler and the bit errors a weak
downlink brings with it are all cut to that shape, hence the name. It was written to test
RFCore, the analysis engine of SSIFT (Satellite Signal Intelligence Forensic Toolkit).

To test an analyser you need signals where you know exactly what went in. Recordings from orbit
don't come with an answer key, and a satellite won't repeat a frame because you asked nicely.
A lot can be simulated on a PC, and the final exam is a live satellite. Satellite TX covers the
step in between: a real transmitter on the desk, a real receiver next to it.

What you get:

- BPSK, QPSK, OQPSK, DBPSK, DQPSK, 8PSK, 16APSK, 16QAM, FSK, GFSK/GMSK, AFSK, PCM/PM
  and CW, with RRC 0.35 or Gauss BT 0.5 pulse shaping
- CCSDS TM, AX.25, raw and PRBS framing, with CRC, Reed-Solomon and convolutional
  coding
- a Data frame screen that changes the frame on purpose: bit errors on the channel bits,
  preamble, sync word, CRC, polarity, headers, and nine ready-made damage profiles
- a Doppler screen for FSK, GFSK/GMSK, AFSK and PCM/PM: a straight offset and drift, or
  the curve of a whole LEO pass
- continuous TX for up to 15 minutes (`CUSTOM` only)
- region limits and a list of protected bands that no setting can switch off

**Status:** development version. It runs on a HackRF One (r9) with a PortaPack, and the
modulator is checked on a PC by demodulating its output. BPSK, QPSK, OQPSK, GMSK, GFSK and
AFSK presets were also received and decoded over the air with an RTL-SDR (see the
[changelog](CHANGELOG.md)). 8PSK, 16APSK and 16QAM have not been checked on air, and the
spectrum has not been measured with an analyser. See [Limitations](#limitations).

**Limitations:** the app and its modulator must fit in 40 kB of memory, so this version
keeps the modulations and framings that satellites use most often. Removed for space:
32APSK, pi/4-DQPSK, 4FSK, PCM/PSK/PM (PM on a subcarrier), RRC 0.2 and 0.5, Gauss BT 0.3,
CCSDS TC with BCH, AX100, Doppler on CW, frames per burst, a frame counter that moves in
continuous TX, the line that showed the payload size, and the presets 8PSK 28k8 raw,
16APSK 38k4 raw and AX.25 BPSK 1200. They may come back if space allows.

## Where the code is

| Part | Path |
| --- | --- |
| App (UI, framing, coding, region limits) | `firmware/application/external/satellite_tx/` |
| Modulator on the M4 | `firmware/baseband/proc_satellite_tx.cpp` |
| Shared types and message | `firmware/common/satellite_tx_types.hpp`, `firmware/common/message.hpp` |
| PC checks and table generators | `tools/` |
| Region data and RF safety notes | `rfc/` |

Branch `main` (this one) has the app, the docs and the PC checks. Branch
`mayhem-pr` has only the firmware changes on top of upstream `next`, as one commit for a pull request.

## What it sends

You choose the modulation, the bit rate, the pulse shape, the framing and the coding
separately. A preset fills in all of them at once. The bit rate is the channel rate on air
(after FEC, before Bi-phase): symbol rate x bits per symbol. The table gives the symbol
rates; the Bitrate field offers each of them times the bits per symbol of the modulation.

| Modulation | Symbol rate | Shape | Bandwidth used by the guard |
| --- | --- | --- | --- |
| FSK | 1000 - 200000 Bd (100000 with Gauss) | none, Gauss BT 0.5 | Carson (2 x dev + rate), x 1.25 without Gauss |
| AFSK (Bell 202) | 1200 Bd | none | 2 x (dev + 3400 Hz) |
| BPSK, QPSK, DQPSK, OQPSK | 1000 - 100000 Bd (64000 with RRC) | half-cosine, RRC 0.35 | 3.2 x rate (half-cosine), 1.35 x rate (RRC) |
| 8PSK, 16APSK, 16QAM | 1000 - 100000 Bd (38400 with RRC) | as above | as above |
| PCM/PM | 1000 - 100000 Bd | none | 2 x (m + 1) x rate |
| CW | 5 - 50 Bd | none | 500 Hz |

- FSK deviation is 100 Hz - 200 kHz, AFSK deviation 500 Hz - 10 kHz. The PM index m is
  0.1 - 1.5 rad.
- 8PSK and 16APSK use the DVB-S2 bit labels (checked against gr-dtv). 16QAM uses a Gray
  map of its own.
- The bandwidth figures hold at least 99 % of the power. The PC test measures this for each
  modulation.
- RRC uses a 6-symbol pulse with alpha 0.35. Its sidelobes reach -36 dBc, so the -40 dBc
  span is about 2.2 x the symbol rate.
  Interpolation images and spurs stay below -40 dBc (PC test, 1 % resolution bandwidth).
- Bi-phase (Manchester) doubles the line rate and the bandwidth. The rate limits apply to
  the doubled rate.
- The baseband has 87.7 cycles per sample and uses at most 80 % of them. So RRC and
  Gauss lower the top symbol rate in the list: RRC 64000 Bd (BPSK, QPSK, OQPSK) and
  38400 Bd (8PSK, 16APSK, 16QAM), Gauss 100000 Bd.

| Framing | Content | Coding |
| --- | --- | --- |
| Raw | the payload as it is | none, Conv |
| PRBS-9, PRBS-15, PRBS-23 | pseudo-random bits for a BER test, up to 1 Mbit | none, Conv |
| AX.25 UI | UI frame `N0CALL` to `CQ` in HDLC, NRZ-I, G3RUH scrambler from 4800 Bd | none |
| CCSDS TM | 16-byte preamble (0x55, 0x33 or 0x0F, see Pattern under [Data frame](#data-frame)), ASM `1ACFFC1D`, TM frame (SCID 0x0AB, VC 0), optional randomizer | CRC (frame error control field only), RS(255,223) dual basis, Conv (k=7, r=1/2), RS + Conv |
| Morse | the payload as CW | none |
| Carrier | an unmodulated carrier for 5 s | none |

- Line code for 1-bit modulations: NRZ-L, NRZ-M or Bi-phase-L (on the Data frame screen).
- NRZ-M, Conv and Bi-phase are applied in the baseband, in that order (NRZ-M in front of
  the encoder, as in CCSDS 131.0-B), so a 4096-bit frame can go out as 8192 or 16384
  channel bits.
- After a Conv stream the encoder gets 8 zero bits and 7 bytes of 0x55, so a Viterbi
  decoder can finish the last bits of a single frame. Airtime includes this tail.
- Repeat sends the frame 1 - 20 times back to back without a gap. On CCSDS TM the preamble
  goes out once: after it, each sync word follows the last bit of the frame before, as in
  CCSDS 131.0-B. Repeat 0 is continuous TX, see [Continuous TX](#continuous-tx).

### Presets

The number in a preset name is the bit rate (`38k4` = 38400 bit/s).

| Preset | Modulation | Framing and coding |
| --- | --- | --- |
| BPSK 9600 CCSDS TM | BPSK 9600 Bd, RRC 0.35 | CCSDS TM, RS, randomizer |
| QPSK 38k4 CCSDS RS+CC | QPSK 19200 Bd, RRC 0.35 | CCSDS TM, RS + Conv, randomizer |
| OQPSK 19k2 CCSDS | OQPSK 9600 Bd, RRC 0.35 | CCSDS TM, RS, randomizer |
| GMSK 9600 CCSDS | FSK, Gauss 0.5, 2400 Hz | CCSDS TM, RS, randomizer |
| PCM/PM 2000 BPL | PCM/PM, m = 1.0, Bi-phase-L | CCSDS TM, RS, randomizer |
| AX.25 AFSK 1200 | AFSK, 3000 Hz | AX.25 |
| AX.25 GFSK 9600 G3RUH | FSK, Gauss 0.5, 3000 Hz | AX.25, G3RUH |
| BER PRBS-15 BPSK 9600 | BPSK, RRC 0.35 | PRBS-15 |
| CW ID 20 Bd | CW | Morse |
| Carrier 5 s | CW | Carrier |

If you change a field, the preset line shows `Custom` until the settings match a preset again.

## Using it

The app is in the **Transmit** menu. The main screen holds the link, the Data frame
screen holds the frame details and the Doppler screen holds the Doppler.

| Field | Meaning |
| --- | --- |
| Region | Band and power limits. `CUSTOM` opens 1 MHz - 6 GHz without region limits; only the blocked bands stay blocked. A fresh install starts in `CUSTOM`. |
| Preset | A complete setup from the table above |
| Mod | Modulation. Next to it: FSK/AFSK deviation in Hz, or the PM index in mrad. |
| Bitrate | Channel bit rate in bit/s. When the modulation changes, the nearest bit rate stays. Next to it: the pulse shape. |
| Frame, Code | Framing and coding. Only the combinations that work are in the lists. |
| Frame: ... | Shows the Data frame profile (`Manual` after a hand edit), coloured by the worst change: white standard, cyan custom, yellow non-standard, red corrupted. The encoder steps through the profiles; OK opens the Data frame screen for single values. With Morse and Carrier it reads `Data frame: n/a` in dim text and does nothing. |
| Frequency | Encoder to step, short press for the keypad, long press to edit single digits |
| Payload | `Text`: up to 64 characters. A text or a file name with `=` is sent, but not restored at the next start. `File`: the first 512 bytes of any file, sent as they are. |
| Repeat | 1 - 20 times back to back. In `CUSTOM` also 0: continuous TX. |
| Gain | TX VGA gain, limited by the region. Starts at 0 every time, it is not saved. |
| RF amp | Only in `CUSTOM`, off at every start |
| Doppler | Right of RF amp: green when Doppler goes out, yellow when a mode is set but nothing goes out (LEO pass without continuous TX, or Linear with offset and drift 0), red when Mode is Off, grey when the modulation has no Doppler (the arrows skip it). OK or a tap opens the [Doppler](#doppler) screen, where the values are. |

- A payload longer than the frame takes is cut to fit. The payload button then turns
  yellow, as it does for a file in Morse (CW sends the text, not the file). With no file
  picked, or an empty text, TX refuses and the status line says why.
- The summary line shows the symbol rate behind the bit rate, the airtime, the occupied
  bandwidth and the repeat count, for example `19200 Bd 1090ms bw 25k x10`. With Conv it
  adds the data rate (half the bit rate) when the line has room. In continuous TX it reads
  `CONT` instead of the airtime.
- The arrow keys move by rows: up and down go to the row above or below, left and right
  to the field before or after in reading order. Left or up on Region goes to the back
  button.
- The bottom line reads `Satellite modulation lab tool` in yellow. While the RF amp is on,
  it shows `RF AMP ON: use attenuator` instead.
- TX changes to STOP while the app sends.
- On the keypad type the decimal point too (`10.`), otherwise the old fraction stays.

Next to the frequency, `LIMIT` means the region's band ends there and `BLOCKED` means the
frequency is on the list of protected bands (GNSS, aeronautical, distress, satellite
segments). Those stay blocked in every region. With Doppler on, both tags look at the
whole span the carrier covers during the TX, not only at the frequency field.

### Continuous TX

Set Repeat to 0 to send the frame back to back until you press STOP, for up to 15
minutes. This is meant for the bench: long recordings, receivers that need time to lock,
and a whole Doppler pass.

- Only in `CUSTOM`. In the other regions Repeat starts at 1, and their airtime and duty
  limits stay as they are. Changing the region during continuous TX stops it.
- Repeat 0 is never saved. The next start of the app is back on 1.
- The same frame goes out every time; the frame counter does not move. On CCSDS TM the
  preamble goes out only at the start.
- The progress bar shows the time against the 15-minute cap. At the cap the TX stops with
  `TX stopped: 15 min cap`. The baseband has its own 15-minute stop, and the app stops the
  radio half a second later if the baseband does not report.
- The RF amp rules do not change.

Doppler works in continuous TX in both modes; `LEO pass` needs it. See [Doppler](#doppler).

## Doppler

The Doppler button on the main screen opens the Doppler screen. Doppler is made in the
baseband: FSK, AFSK and PM add it to the phase they already keep. CW and the linear
modulations (BPSK, QPSK, OQPSK, 8PSK, 16APSK, 16QAM) have no Doppler in this version: the
Doppler button is grey, and a mode set earlier is not sent.

| Row | Values | Notes |
| --- | --- | --- |
| Mode | Off, Linear, LEO pass | yellow when on: the receiver must track the frequency |
| Offset | -50.0 to +50.0 kHz, step 0.1 kHz | Linear: the carrier offset at the start of each TX |
| Peak | -50.0 to +50.0 kHz, step 0.1 kHz | LEO pass: the Doppler at the ends of the pass (same value as Offset) |
| Drift | -2000 to +2000 Hz/s, step 10 Hz/s | Linear: how fast the offset moves |
| Pass | 60 - 900 s, step 10 s | LEO pass: the length of the pass |

- Up and down pick a row. Left, right or the encoder change the value. On Offset, Drift
  and Pass left and right take big steps (1 kHz, 100 Hz/s, 100 s) and the encoder small
  ones (100 Hz, 10 Hz/s, 10 s).
- `Defaults` sets Mode to Off. The values stay for the next time.
- The Doppler is not part of the frame: the Data frame `Defaults`, the profiles and a
  framing change leave it as it is.

Linear works in a burst and in continuous TX. Each TX starts at the offset and moves by the
drift; repeats carry on the drift. The carrier stops at +-50 kHz and stays there, so a long
or continuous TX never walks further. The region check covers the whole walk: the burst,
or all 15 minutes of a continuous TX, up to that limit.

LEO pass works only in continuous TX (Repeat 0, `CUSTOM`). Otherwise no Doppler is sent,
the Doppler button is yellow and the Mode row says what is missing: `LEO: Repeat 0` in
`CUSTOM`, `LEO: CUSTOM only` in the other regions, where Repeat 0 is not offered. The carrier follows the Doppler
curve of a LEO pass of the set length: it starts at +95 % of the peak, crosses 0 in the
middle, ends at -95 % and stays there if the TX goes on. The curve is
f(t) = -f_max (t - t_c) / sqrt((t - t_c)^2 + tau^2), with tau set for the 95 % ends. The
phase stays continuous. The region check covers the carrier +- the peak before TX starts.

## Data frame

The Data frame screen controls how the bit stream is built before modulation. The
defaults always give a valid, standard frame for the framing on the main screen. Every
change is deliberate, and its colour says how far it moves the frame from the standard.

- Up and down pick a row. Left, right or the encoder change the value. OK opens the
  keyboard on text rows (sync word, callsigns).
- Rows that do not apply to the framing are not shown. When there are more rows than
  lines (CCSDS with N bits), the list scrolls with the selection.

  | Framing | Rows |
  | --- | --- |
  | CCSDS TM | 12, with FSK, BPSK and PCM/PM 13 (Line code) |
  | AX.25 | 10 |
  | Raw | 9, with FSK, BPSK and PCM/PM 10 (Line code) |
  | PRBS | 3 (Profile, Errors, Polarity), with FSK, BPSK and PCM/PM 4 (Line code) |
  | Morse, Carrier | the screen is not available, there is no data frame |

  One row more with N bits or Burst (Error bits), one less on AFSK (no Polarity).
- The bottom lines show the burst size against the 4096-bit buffer, the state of the
  frame and what a receiver set up for the standard frame should make of it. A burst
  that does not fit shows `too long: no TX` and TX refuses it.
- `Defaults` restores the standard frame. Changing the framing or picking a preset on the
  main screen does the same.
- TX stays on the main screen.

| Colour | Meaning | Examples |
| --- | --- | --- |
| White | Standard | the defaults |
| Cyan | Changed, still standard: a normal decoder reads it | other SCID, VCID, callsigns, start counter, longer preamble |
| Yellow | Non-standard: the receiver needs matching settings | custom sync word, inverted polarity, other bit order, other scrambler, other CRC type, shorter preamble or other pattern |
| Red | Deliberately broken | wrong CRC, bit errors, the inverted standard sync word |

| Row | Values | Notes |
| --- | --- | --- |
| Profile | see below, or `Manual` | sets the rows below; any edit afterwards shows `Manual` |
| Errors | Off, N bits, Burst, BER 1e-4, 1e-3, 1e-2 | red |
| Error bits | 1 - 64 | for N bits and Burst |
| Preamble | 0 - 128 bytes (AX.25: 1 - 128 flags, with G3RUH 4 - 128) | default: the framing's own (AX.25: about 50 ms of flags). A G3RUH descrambler loses the first 17 bits, so fewer than 4 flags leave it without an opening flag. |
| Pattern | 55, AA, 00, 7E, 33, 0F | default 55, 7E on AX.25 (HDLC flags). On CCSDS TM and Raw 33 for 2 bits a symbol (QPSK, OQPSK, DQPSK) and 0F for 4 (16APSK, 16QAM), with Conv 55 and 33: 55 would be a bare carrier there. |
| CRC | None, CRC-16 CCITT, CRC-16 X.25, CRC-32, Wrong | `Wrong` = the standard CRC inverted; only where the framing has a CRC |
| Polarity | Normal, Inverted | the whole channel stream; not shown for AFSK and CW |
| Bit order | MSB first, LSB first | per byte of the transfer frame |
| Sync word | hex, 8, 16, 24 or 32 bits | empty = the framing's own; Raw has none by default. Half a byte is refused. The standard word inverted is red. |
| SCID, VCID, Start count | 0 - 1023, 0 - 7, 0 - 255 | CCSDS TM |
| Dest, Source | `CALL-SSID`, 6 characters, SSID 0 - 15 | AX.25 |
| Scrambler | None, CCSDS, G3RUH | default: the framing's own |
| Line code | NRZ-L, NRZ-M, Bi-phase | link setting, part of the presets, not coloured |

Order of the stream: preamble, then header, payload and CRC, then bit order, then RS,
then the scrambler, then sync word and the line format (HDLC for AX.25). Bit order works on the frame bytes including the
CRC, after the CRC is computed and before RS and the scrambler; preamble and sync word are
not touched. On AX.25 G3RUH runs over the NRZ-I line bits as usual, and CCSDS runs over
the whole HDLC stream.

Bit errors are made in the baseband on the channel bits: after NRZ-M and the
convolutional encoder, before Bi-phase and the mapper, so they test the receiver's FEC.
The preamble and the sync words are never hit, so the receiver can still lock.

- N bits: N different random places in the first pass.
- Burst: N bits in a row at one random place in the first pass.
- BER: every channel bit flips with that probability, in every pass.

After the TX the status line shows how many bits were flipped. A new random seed is used
for every TX.

### Profiles

A profile is the standard frame plus a set of changes, picked in one row. The name is
coloured by the expected result: white standard, cyan decodes, yellow at the edge, red
rejected.

| Profile | Changes | Expected with FEC (TM RS or Conv, Raw Conv) | Expected without FEC |
| --- | --- | --- | --- |
| Standard | none | decode | decode |
| Light noise | BER 1e-4 | decode | reject (no FEC) |
| Few bit flips | 4 bits | decode | reject (no FEC) |
| Burst errors | burst of 24 bits | edge (RS copes, Viterbi without interleaving does not) | reject (no FEC) |
| FEC edge | BER 1e-3 | edge | reject (no FEC) |
| Polarity flip | inverted polarity | edge (decode on AX.25 and NRZ-M) | edge (decode on AX.25 and NRZ-M) |
| Weak sync | shortest preamble (none, 1 flag on AX.25, 4 with G3RUH), BER 1e-4 | edge | reject (no FEC) |
| Bad CRC | wrong CRC, no bit errors | reject (TM, AX.25) | reject (TM, AX.25) |
| Heavy noise | BER 1e-2 | reject | reject (no FEC) |
| Wrong sync | inverted sync word | reject | reject |

A profile that would change nothing is skipped: `Bad CRC` on a framing without a CRC (Raw,
PRBS), `Wrong sync` on a framing without a sync word (Raw, AX.25, PRBS) and
`Polarity flip` on AFSK. A profile keeps the callsigns, SCID, VCID and start counter; it
resets the other rows before its own changes. Doppler is on its own screen, not in a profile.

The rule behind the expectation, for a receiver set up for the standard frame:

1. Reject: a wrong CRC, a sync word the receiver does not look for, or BER 1e-2.
2. Reject (no FEC): any bit error when the framing has no FEC (Raw without Conv,
   CCSDS TM with CRC only, AX.25).
3. Edge: a burst, BER 1e-3, more than 8 flipped bits, or any yellow setting.
4. Decode: everything else.

### What is saved

The settings are written to `tx_satellite` when you leave the app and at every TX start,
as soon as the baseband has taken the setup. Pulling the USB cable or flashing loses at
most the changes made since the last TX. Both writes follow the same rules below; the
running TX keeps its red settings and Repeat 0, only the file leaves them out.

The Data frame rows are saved with the other settings in `tx_satellite`, except the red
ones: bit errors, the wrong CRC and an inverted standard sync word are never written, so
after a restart the frame is valid again. A profile name is kept only if it has no red
setting (`Standard` and `Polarity flip`); after any other profile the next start shows
`Standard`. A file saved on the old `LEO Doppler` profile starts on `Standard`. Values read
from the file are range checked.

The Doppler mode, offset, drift and pass length are saved (`doppler_mode`,
`doppler_offset`, `doppler_drift`, `doppler_pass`). A file from before `doppler_mode`
starts in Linear if it has an offset or a drift, else Off. A saved `LEO pass` comes back
with Repeat 1, so it stays yellow (`LEO: Repeat 0`) until Repeat is set to 0 again.

The bit rate is saved as `bitrate`. A file from before it has only `rate` (the symbol
rate) and the old modulation numbers; both are converted when the app starts. A file that
had pi/4-DQPSK, 32APSK, 4FSK, PCM/PSK/PM, CCSDS TC or AX100 selected starts with the first
preset. A file saved on one of the removed presets keeps its fields, and the preset line
shows `Custom` or the preset they match.
A saved Gauss BT 0.3 loads as Gauss BT 0.5, and a saved RRC 0.2 or 0.5 as RRC 0.35.

## Versions

Versions always have three numbers, `vRELEASE.MAINTENANCE.FIX`. Each one is a git tag on
`main` with an entry in [CHANGELOG.md](CHANGELOG.md).

| Number | Goes up when |
| --- | --- |
| RELEASE | the app is reworked or gets something big (v2: per-layer settings) |
| MAINTENANCE | a smaller feature or screen change, or a move to a newer Mayhem (v2.3.0: Mayhem 3.0) |
| FIX | bugs are fixed and nothing else changes (v2.2.1) |

A number that goes up sets the ones after it to 0. Most versions from here on are fixes.

The `mayhem-pr` branch holds the firmware without the docs and PC checks, as the base for
a Mayhem pull request. It is rebuilt from `main` at each release. The app
and the firmware image must come from the same build: Mayhem refuses an app built for
another firmware.

## Limitations

The PortaPack runs the modulator on the 200 MHz Cortex-M4 of the HackRF at 2.28 Msps, with
an 8-bit DAC, and the app and its modulator share 40 kB of memory. That sets hard limits,
and some things are cut back because of them:

- Symbol rates are capped per modulation so the M4 keeps a margin: 100 kBd for PSK and QAM
  with half-cosine shaping and for PM, 64 kBd for BPSK/QPSK/OQPSK with RRC, 38.4 kBd for
  8PSK/16APSK/16QAM with RRC, 100 kBd for GFSK/GMSK, 200 kBd for plain FSK. Real downlinks
  in the Mbit/s range and DVB-S2 are out of reach.
- The heaviest allowed settings (QPSK with RRC at 64 kBd, 8PSK/16APSK/16QAM with RRC at
  38.4 kBd, GFSK/GMSK at 100 kBd) use about 80 % of the M4 by calculation. They have not been
  measured on the device yet and may show glitches. If you see any, use a lower rate.
- Doppler works on FSK, GFSK/GMSK, AFSK and PM. CW, PSK, APSK and QAM do not get
  Doppler in this version: rotating them after the RRC filter is more than the M4 can do in
  real time.
- A burst is 60 s at most, so it shows a slice of a pass. The whole pass needs continuous
  TX, which runs only in `CUSTOM`, for 15 minutes at most, and repeats one frame without
  moving its counter. A Linear drift stops at +-50 kHz.
- 16APSK and 16QAM are limited in accuracy by the 8-bit DAC.
- Gaussian shapes are offered only below their rate cap. Lower the bit rate first to see
  them.
- The line under the payload that showed the payload size was removed to make room for
  the Doppler screen. A cut payload still turns the payload button yellow.
- Not everything fits in the 40 kB: the app has 124 bytes free of 40960. This
  version keeps the most common modulations, shapes and framings; the list of what was removed is at the top of this file.
- One frame per burst. Several frames with counters did not fit in memory.
- PCM/PSK/PM (PM on a subcarrier) was removed to make room for continuous TX. PCM/PM on the
  carrier stays.

This is a development project and bugs are expected. If you find one, please open an [issue](https://github.com/rz-x/Satellite-TX/issues)
with the firmware version, the preset or the settings you used, and what
you saw or decoded. Recordings and decoder output help a lot.

## Safety

The app works with an antenna or on a cable. If you connect the HackRF directly to a receiver,
put about 60 dB of attenuation in between, or you can damage the receiver. The RF amp adds
about 11 dB.
The region limits are there to prevent mistakes; they are not legal advice, and a HackRF is
not a certified radio. You are responsible for what you transmit. More in
[rfc/RF_SAFETY.md](rfc/RF_SAFETY.md).

## Building

Same as Mayhem:

```
git submodule update --init --recursive
docker build -t portapack-dev -f dockerfile .
docker run --rm -u $(id -u):$(id -g) -e HOME=/tmp -e VERSION_STRING=satellite-tx \
    -v "$PWD":/src portapack-dev \
    bash -c "mkdir -p /src/build && cd /src/build && cmake .. && make firmware"
```

Copy the `.ppma` files to `/APPS` on the SD card and flash the firmware from the same build.
Mayhem only starts apps that match its own version.

- After `flash` in the USB serial shell the board can stay in DFU mode. Unplug the USB cable
  and plug it in again to start the new firmware.
- To copy files over USB, use the app `SD over USB`. Writing a 1 MB file with the shell
  command `fwb` hung the device in our test.

## PC checks

```
python3 tools/test_satcore.py            # framing, coding, gr-satellites cross-check
python3 tools/test_proc_satellite_tx.py  # modulator: demodulates the output, checks bandwidth and airtime
python3 tools/test_fw_guard.py           # region limits
python3 tools/test_ui_layout.py          # both screens: overlap, bounds, text widths, settings rules
```

The test programs are built with AddressSanitizer and UBSan. The gr-satellites and gr-dtv
cross-checks are skipped if GNU Radio is not installed.

Generated headers, each with `--check` to compare without writing:

- `rfc/regions.json` holds the region limits: `python3 tools/gen_regions_header.py`.
- RRC filters and constellations: `python3 tools/gen_rrc_table.py`.
- Gauss filters: `python3 tools/gen_gauss_table.py`.

## License

GPL-3.0, see [LICENSE](LICENSE). Mayhem and its authors: see the
[upstream project](https://github.com/portapack-mayhem/mayhem-firmware).
