# Satellite TX

Satellite modulation lab tool for the HackRF One with a PortaPack. It is an app for the
[PortaPack Mayhem](https://github.com/portapack-mayhem/mayhem-firmware) firmware that sends
test signals with the modulations small satellites use, so you can check a receiver, a
decoder or a scope setup without waiting for a pass.

This repository is a fork of Mayhem. The app is in
`firmware/application/external/satellite_tx`, its baseband is
`firmware/baseband/proc_satellite_tx.cpp`.

**Status:** runs on a HackRF One (r9) with a PortaPack. The modulator is checked on a PC by
demodulating its output. The transmitted signal has not been measured yet.

## What it sends

| Modulation | Rates | Framing |
| --- | --- | --- |
| FSK, MSK | 1200 Bd | AX.25 |
| GFSK, GMSK | 4800, 9600, 19200 Bd | AX.25, 9600 Bd GFSK with G3RUH |
| AFSK (Bell 202) | 1200 Bd | AX.25 |
| BPSK | 1200, 9600 Bd | AX.25, 9600 Bd with G3RUH |
| QPSK, OQPSK | 9600 bit/s | AX.25 |
| CW | 20 Bd | Morse |
| Carrier | 5 s | none |

AX.25 frames are UI frames from `N0CALL` to `CQ`, with NRZ-I and the usual FCS.

## Using it

The app is in the **Transmit** menu.

| Field | Meaning |
| --- | --- |
| Region | Band and power limits. `CUSTOM` opens 1 MHz - 6 GHz for work on a cable. |
| Modulation | Modulation, rate and framing |
| Frequency | Encoder to step, short press for the keypad, long press to edit single digits |
| Payload | `Text`: up to 64 characters. `File`: the first 256 bytes of any file, sent as they are. |
| Repeat | 1 - 20 times back to back |
| Gain | TX VGA gain, limited by the region |
| RF amp | Only in `CABLE` and `CUSTOM`, off at every start |

On the keypad type the decimal point too (`10.`), otherwise the old fraction stays.

Next to the frequency, `LIMIT` means the region's band ends there and `BLOCKED` means the
frequency is on the list of protected bands (GNSS, aeronautical, distress, satellite
segments). Those stay blocked in every region.

## Safety

Use a cable and an attenuator, at least 60 dB into a receiver. The RF amp adds about 11 dB.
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

## PC checks

```
python3 tools/test_satcore.py            # framing and line coding
python3 tools/test_proc_satellite_tx.py  # modulator
python3 tools/test_fw_guard.py           # region limits
```

`rfc/regions.json` holds the region limits; run `python3 tools/gen_regions_header.py` after
a change.

## License

GPL-3.0, see [LICENSE](LICENSE). Mayhem and its authors: see the
[upstream project](https://github.com/portapack-mayhem/mayhem-firmware).
