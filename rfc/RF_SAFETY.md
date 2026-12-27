# RF safety and region limits

Satellite TX is a lab tool. Transmit into a cable or a dummy load unless you have a reason
not to.

## Cable

- HackRF One, full TX gain, 433 MHz: about +5 to +10 dBm. Not measured per board.
- Use at least 60 dB of fixed attenuation into a receiver. An RTL-SDR takes about +10 dBm
  before damage and saturates far earlier; -40 to -20 dBm at its input is a good target.
- Start at gain 0 and go up in small steps.
- The RF amp adds about 11 dB. Add at least 10 dB of attenuation before switching it on, and
  check the input rating of the scope or analyser.

## Antenna

- Small antenna, receiver on the same bench, 1 mW ERP at most.
- The app never transmits on the protected bands listed in `regions.json`, in any region.
- A HackRF is not a certified short-range device, even inside the limits below. You are
  responsible for the emission.

## Region limits

A research summary, not legal advice. `EU433` and `EU433-NB` are in `regions.json`; the app
shows the rows that are enabled there.

| Region | Band / limit | Source to verify | Status |
| --- | --- | --- | --- |
| EU433 | 433.05-434.79 MHz, 10 mW ERP, duty <= 10 % | ERC Recommendation 70-03, Annex 1, item g1 (current edition, CEPT) | checked, March 2024 edition |
| EU433-LP | same band, 1 mW ERP, no duty limit | ERC 70-03 Annex 1, item g2 | checked, March 2024 edition |
| EU433-NB | 434.04-434.79 MHz, 10 mW ERP, <= 25 kHz | ERC 70-03 Annex 1, item g3 | checked, March 2024 edition |
| EU868 | 868.0-868.6 MHz, 25 mW ERP, duty <= 1 % | ERC 70-03 Annex 1, item h1.5 | checked, March 2024 edition |
| US915 | 902-928 MHz, 50 mV/m at 3 m (= 0.75 mW EIRP), any modulation | 47 CFR 15.249(a) | checked 2026-11-16 |
| US2400 | 2400-2483.5 MHz, 50 mV/m at 3 m | 47 CFR 15.249(a) | checked 2026-11-16 |
| US433 | 433.05-434.79 MHz, 4400 uV/m at 3 m (= 5.8 uW EIRP); each TX <= 1 s, silence >= 30 x TX and >= 10 s; bandwidth <= 0.25 % | 47 CFR 15.231(e), (c) | checked 2026-11-16 |
| CA915 | 902-928 MHz, 50 mV/m at 3 m | ISED RSS-210 Issue 11 (2024-06-25), B.10, table B2 | checked 2026-11-16 |
| CA2400 | 2400-2483.5 MHz, 50 mV/m at 3 m | RSS-210 Issue 11, B.10, table B2 | checked 2026-11-16 |
| CA433 | 433.05-434.79 MHz, same numbers as US433 | RSS-210 Issue 11, A.1.4, A.1.5, table A2 | checked 2026-11-16 |
| CUSTOM | 1 MHz - 6 GHz minus the protected bands, into an attenuator | no emission | always available |

- ERC 70-03 is re-issued with amendments and countries implement it differently. Check the
  current edition at <https://www.ecodocdb.cept.org> and your national rules.
- US and Canadian limits are field strengths. EIRP = (E x 3 m)^2 / 30, so 50 mV/m is
  0.75 mW and 4400 uV/m is 5.8 uW.
- 433 MHz in the US and Canada is not a general data band. The `US433` and `CA433` rows
  follow 15.231(e) / RSS-210 A.1.5: 1 s bursts, long silence, low field strength.

## What the app enforces

- The whole signal stays inside a band of the region. The app takes the occupied bandwidth
  from the modulation, rate, shape, deviation and line code (formulas in the README). Each
  formula holds at least 99 % of the power; `tools/test_proc_satellite_tx.py` measures this
  on the modulator output.
- Airtime counts the coded bits (Conv and its flush tail, Bi-phase), every repeat and the
  RRC tail. On CCSDS TM the preamble counts once, because it goes out once.
  The baseband refuses a burst over 60 s on its own as well. Continuous TX is the one
  exception, see below.
- The guard gets the 99 % bandwidth. For RRC the -40 dBc span is wider (about 2.2 x the
  symbol rate at alpha 0.35), so keep a margin to the band edge.
- A region change during a burst stops it. If the baseband's end message is lost, the app
  stops the radio 500 ms after the planned airtime. If the baseband does not confirm the
  setup within 1 s (it refused it), the app stops the radio at once.
- A TX that ends early (STOP, a region change) is charged with its real time on air, for
  the hourly budget and for the silence after it.
- The silent period after a US433 or CA433 burst applies after a switch to any region.
- Rate limits, in the app and again in the baseband: at most 100000 Bd for the PSK, APSK,
  QAM and PM modulations and 200000 Bd for FSK, only 1200 Bd for AFSK, 5 - 50 Bd for CW.
  The screen shows the bit rate (symbol rate x bits per symbol); the limits are on the
  symbol rate. The baseband refuses any other setup and sends nothing.
- Doppler in Linear mode moves the carrier: it starts at the offset (up to +-50 kHz) and
  drifts up to +-2000 Hz/s, in a burst or in continuous TX. The baseband stops the
  carrier at +-50 kHz. The guard checks the whole span the carrier covers, from the start
  offset to the end of the drift (the burst, or all 15 minutes of a continuous TX, up to
  that limit), plus the occupied bandwidth, against the region bands and the protected
  bands. A bandwidth class counts the span as well. The baseband refuses an offset or
  drift outside these limits, and Doppler on CW or a linear modulation.
- In LEO pass mode, only in continuous TX, the Doppler follows a pass between +95 % and
  -95 % of the peak. The guard checks the carrier +- the full peak, plus the occupied
  bandwidth, before TX starts. The baseband refuses a pass in a burst and a pass shorter
  than 60 s or longer than 900 s.
- The baseband must finish each sample in time (2.28 MS/s, 200 MHz M4). RRC and Gauss
  shaping therefore cap the symbol rate below the general limit (README, What it sends);
  app and baseband apply the same rule.
- A fresh install, and a settings file with an unknown region name, start in `CUSTOM`.
  `CUSTOM` is meant for a cable and an attenuator: pick a band region before using an
  antenna. Gain starts at 0 and the RF amp is off at every start, whatever was saved.
- TX gain cap per region; the RF amp works only in `CUSTOM`.
- 60 s per transmission at most, 1 s in `US433` and `CA433`.
- Continuous TX (Repeat 0) only in `CUSTOM`, 15 minutes at most. The app offers Repeat 0
  only there and the guard refuses it in every other region. The baseband counts the
  samples and stops at 15 minutes on its own; the app stops the radio 500 ms after that if
  the end message is lost. Repeat 0 is never saved, so a restart is back on 1. A region
  change stops the TX.
- Duty cycle per hour and silence after a burst, where the region asks for them. The count
  starts again when the app is restarted.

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

- None of this changes the emission limits: bandwidth, airtime, duty cycle and gain are
  checked the same way for every frame.
- Red settings (bit errors, wrong CRC, the inverted standard sync word) are never saved.
  After a restart the app sends a valid frame again.
- Inverted polarity and channel bit errors are made in the baseband; they do not change
  the bit rate, the bandwidth or the airtime.
- Doppler is off unless it is set on the Doppler screen. It does not change the airtime;
  it widens the span the guard checks.
