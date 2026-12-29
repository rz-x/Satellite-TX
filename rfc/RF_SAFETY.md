# RF safety

Satellite TX works with an antenna or on a cable. The app does not check which one you use,
and it does not check the frequency or the power.

## Cable

- HackRF One, full TX gain, 433 MHz: about +5 to +10 dBm. Not measured per board.
- Between the HackRF and a receiver, use about 60 dB of fixed attenuation. An RTL-SDR takes about +10 dBm
  before damage and saturates far earlier; keep its input below -20 dBm.
- Start at gain 0 and go up in small steps.
- The RF amp adds about 11 dB. Add at least 10 dB of attenuation before switching it on, and
  check the input rating of the scope or analyser.

## Antenna

- Small antenna, receiver on the same bench, 1 mW ERP at most.
- Pick a frequency you may use where you are, and keep the whole signal inside its band. The
  summary line shows the occupied bandwidth; add the Doppler range to it.
- Stay away from bands where a signal can hurt somebody: 406.0-406.1 MHz (distress beacons),
  108-137 MHz (aeronautical), 1164-1300 and 1559-1610 MHz (GNSS). Satellite downlinks and the
  amateur satellite segment at 435-438 MHz are no place for test bursts either.
- A HackRF is not a certified short-range device. You are responsible for the emission.

## What the app enforces

- Airtime counts the coded bits (Conv and its flush tail, Bi-phase), every repeat and the
  RRC tail. On CCSDS TM the preamble counts once, because it goes out once.
  The baseband refuses a burst over 60 s on its own as well. Continuous TX is the one
  exception, see below.
- If the baseband's end message is lost, the app stops the radio 500 ms after the planned
  airtime. If the baseband does not confirm the setup within 1 s (it refused it), the app
  stops the radio at once.
- Rate limits, in the app and again in the baseband: at most 100000 Bd for the PSK, APSK,
  QAM and PM modulations and 200000 Bd for FSK, only 1200 Bd for AFSK, 5 - 50 Bd for CW.
  The screen shows the bit rate (symbol rate x bits per symbol); the limits are on the
  symbol rate. The baseband refuses any other setup and sends nothing.
- Doppler in Linear mode moves the carrier: it starts at the offset (up to +-50 kHz) and
  drifts up to +-2000 Hz/s, in a burst or in continuous TX. The baseband stops the
  carrier at +-50 kHz and refuses an offset or drift outside these limits, and Doppler on CW
  or a linear modulation.
- In LEO pass mode, only in continuous TX, the Doppler follows a pass between +95 % and
  -95 % of the peak. The baseband refuses a pass in a burst and a pass shorter than 60 s or
  longer than 900 s.
- The baseband must finish each sample in time (2.28 MS/s, 200 MHz M4). RRC and Gauss
  shaping therefore cap the symbol rate below the general limit (README, What it sends);
  app and baseband apply the same rule.
- Gain and RF amp are saved. The app starts with the last values, so check them before START.
  At the first start the gain is 35 dB (16 dB on the Pro), the default of
  Mayhem, and the RF amp is off.
- 60 s per transmission at most. Continuous TX (Repeat 0) runs for 15 minutes at most: the
  baseband counts the samples and stops on its own, and the app stops the radio 500 ms after
  that if the end message is lost. Repeat 0 is never saved, so a restart is back on 1.

The summary line shows the 99 % bandwidth (formulas in the README);
`tools/test_proc_satellite_tx.py` measures it on the modulator output. For RRC the -40 dBc
span is wider, about 2.2 x the symbol rate at alpha 0.35, so keep a margin to the band edge.

## Data frame and test signals

The Data frame screen can send frames that a receiver must reject: bit errors, a wrong
CRC, a wrong sync word. They are for testing a decoder on the bench. The colours on the
screen say how far a frame is from the standard:

| Colour | Meaning |
| --- | --- |
| White | standard frame |
| Cyan | changed, a normal decoder still reads it |
| Yellow | non-standard, the receiver needs matching settings |
| Red | deliberately broken |

- The airtime limits are the same for every frame.
- Red settings (bit errors, wrong CRC, the inverted standard sync word) are never saved.
  After a restart the app sends a valid frame again.
- Inverted polarity and channel bit errors are made in the baseband; they do not change
  the bit rate, the bandwidth or the airtime.
- Doppler is off unless it is set on the Doppler screen. It does not change the airtime;
  it widens the span the signal covers.
