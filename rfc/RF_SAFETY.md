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
| CABLE | the licence-free bands above, into an attenuator | no emission | always available |
| CUSTOM | 1 MHz - 6 GHz minus the protected bands, into an attenuator | no emission | always available |

- ERC 70-03 is re-issued with amendments and countries implement it differently. Check the
  current edition at <https://www.ecodocdb.cept.org> and your national rules.
- US and Canadian limits are field strengths. EIRP = (E x 3 m)^2 / 30, so 50 mV/m is
  0.75 mW and 4400 uV/m is 5.8 uW.
- 433 MHz in the US and Canada is not a general data band. The `US433` and `CA433` rows
  follow 15.231(e) / RSS-210 A.1.5: 1 s bursts, long silence, low field strength.

## What the app enforces

- The whole signal stays inside a band of the region.
- TX gain cap per region; the RF amp works only in `CABLE` and `CUSTOM`.
- 60 s per transmission at most, 1 s in `US433` and `CA433`.
- Duty cycle per hour and silence after a burst, where the region asks for them. The count
  starts again when the app is restarted.
