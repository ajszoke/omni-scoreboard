# Hardware — friends-and-family boards

_Scouted 2026-11-25 for the production run of family boards; Pi stock and prices re-checked 2026-11-28. Prices move, so re-check them before any order._

## The reference board

The reference board is a Raspberry Pi 3 Model A+ (512 MB, `isolcpus` on core 3), driving four 64x32 panels in a U (`quad_128x64`) through an Adafruit HAT with the GPIO 4–18 PWM mod (`adafruit-hat-pwm`).
- **Today:** it runs only the display process (`tools/board_frame_sink.py`); the app renders on a dev machine.
- **The panels:** the original Adafruit panels are no longer sold.
- **No RESET button:** its `adafruit-hat-pwm` mapping drives GPIO26, the button's pin, as row address B (below).

## Panels

**Waveshare RGB-Matrix-P4-64x32** (Amazon B0B2ZC85KN), the user's pick for new boards:

| | |
|---|---|
| Resolution | 64x32 |
| Pitch | 4 mm |
| Size | 256x128 mm |
| Scan | 1/16 |
| Connectors | HUB75 in and out |
| Power | up to 20 W (5 V, 4 A) a panel |
| In the box | a 16-pin ribbon and a power-terminal adapter |
| Price, Waveshare direct | about $16–18 |

**Profile sizes with these panels:** single 256x128 mm, stack 256x256 mm, quad 512x256 mm.
- A quad is larger than most print beds, so a printed frame comes in sections.
- Supply about 4 A a panel at 5 V: 16 A for a quad.

**Panel type:** Waveshare's pages for this panel name no driver chip, and batches vary (Waveshare's P5 panel asks for FM6127).
- Bring the first panel up with no panel type. If it stays dark, try `--led-panel-type=FM6126A`, then `FM6127`.
- The sink takes it as `--panel-type FM6126A` (or `FM6127`), and refuses to start on bindings that can't set one.
- **The first four (2026-12-21) need none:** each lit on its own, on port 1 of a Triple Bonnet, with no panel type. A
  dark tile there was its ribbon in the OUT socket; it lit once moved to IN.

**Brightness costs color depth.** hzeller's driver works in 11-bit levels after its luminance correction, and shows
only the top `--pwm-bits` of them. At the sink's default of 6, a full-strength color drops below the lowest level
shown under about 13% brightness, and the panel stays dark (it lit at 5% with all 11). A board that dims needs more
bits, at some cost in refresh rate.

## Pi and adapter

**What decides the Pi is render cost.** Median milliseconds a frame on one core, measured 2026-11-25:

| | Quad NFL | Quad NBA | Stack NFL | Single NFL |
|---|---|---|---|---|
| Pi 3A+, before #131 | 104 | 82 | 61 | 39 |
| Pi 3A+, after #131 | 11.7 | | | |
| i7-1360P, before #131 | 2.6 | 2.2 | 1.6 | 1.0 |

- **Why the drop:** before #131, about 55% of a frame was re-rasterizing the same text in pure Python, and about 17% was recomputing each matchup's visual treatment. Caching both and pasting in C took a quad frame from 104 ms to 11.7 ms, within the app's 10 fps.
- **The Pi Zero 2 W, measured 2026-12-22** (`main` @ `0f37d9f`, Python 3.13, render into `PillowCanvas` only, from NFL, NBA and MLB fixture cards at a simulated 10 fps, warm caches):

| Zero 2 W, ms a frame | Median | p99 | Max |
|---|---|---|---|
| Quad NFL | 3.7 | 4.6 | 6.1 |
| Quad NBA | 3.4 | 8.1 | 10.0 |
| Quad MLB | 3.6 | 4.2 | 7.2 |
| Stack (all three) | 2.7–3.1 | 3.1–5.7 | 35.8 (one frame) |
| Single (all three) | 2.0–2.3 | 2.8–3.0 | 4.0 |

  - Every profile fits 10 fps with room: about 20 times the cost on an i7-1360P, far under the 16 ms projected from the 3A+. The 3A+'s 11.7 ms came from another harness and Python 3.9, so the two don't compare directly.
  - **One-time hitches:** the first frame of a fresh process takes 115–715 ms (the quad's is the longest), and the first card that needs a new font repeats it once (126–451 ms), as bdfparser parses each BDF in pure Python. Preloading the fonts at startup would move that cost there.
  - The process peaks at 35–50 MB.
- **Still to do on the device:** `MatrixDisplaySink`/`MatrixCanvas` set pixels one at a time from Python. Render into `PillowCanvas` and push one `SetImage`, as the sink does.

**Pis, 2026:**

| Model | Price | Notes |
|---|---|---|
| Zero 2 W | $15 list; $16.35–19.05 at US stores | no 2026 rise in list price; LPDDR2 stock; in production to at least 2030; sold out in the US (below) |
| Pi 3 line | | no 2026 rise; in production to at least 2030 |
| Pi 4, 2 GB | about $67.50 | rose with memory costs from October 2026 |
| Pi 5, 2 GB | about $77.50 | rose with memory costs; the 16 GB is $385 from 2 Nov 2026 |

**Zero 2 W stock, 2026-11-28:**
- **Sold out** at every US store checked: Adafruit, PiShop.us, CanaKit, SparkFun and Micro Center.
- **The cause** is short substrate capacity for its RP3A0 chip, not memory.
- **Restocks** arrive in small batches that sell out within days, and no date is posted.
- **New boards on eBay** ran about $55–70.
- **The in-stock fallback** with the same cores is the Pi 3 B+: $40 at PiShop.us, in stock.

**Adapter:** the Adafruit Triple LED Matrix Bonnet (#6358), $9.95.
- It has three chains and works on Pi 0–5, but has no onboard power.
- Its regular and `active3` pinouts put OE on GPIO 18, so hardware pulses need no jumper.
- **Family boards use two of its three ports.** Port 3 is reserved, to free GPIO26 for the RESET button (below).
- The sink takes the `regular` mapping as `--gpio-mapping regular`, and a second chain as `--parallel 2`. A quad is two chains of two with no pixel mapper: `--gpio-mapping regular --chain 2 --parallel 2 --pixel-mapper ''`. The sink refuses `--parallel 3` (the reserved port) and a second chain on a single-port mapping, before it takes the panel.

**Drivers:**
- hzeller's rpi-rgb-led-matrix supports Pi 1–5. The Pi 5 uses the RP1's RIO or PIO backends; the README's own status note on it is inconsistent.
- Adafruit's Piomatter, for the Pi 5, is alpha.
- `requirements.rpi.txt` pins hzeller at 41809e4. Upstream moved to 39e03bc in 2026-11, so take that bump when setting up the family boards, and smoke-test the sink on it.

## The RESET button

_Settled 2026-11-30. Its gestures, the reset sequence and the service are in `docs/design/family-service-2026-11.md` ("The RESET button")._

- **The switch:** one recessed, normally open momentary switch on the enclosure, labeled **RESET / HOLD 10s**. The enclosure (M5-005) needs a recessed opening for it.
- **The pin:** BCM26, physical pin 37, active low. The switch pulls it to ground (pin 39 is beside it) against a pull-up to 3.3 V of about 10 kΩ, through a 1 kΩ series resistor. These are prototype values.
- **The 1 kΩ is required.** The adafruit-hat mappings (the sink's default among them) drive BCM26 and BCM16, and so does a third port in `regular`: a sink started with the wrong settings would otherwise short a driven pin through a closed switch.
- **Wire it at the Pi's own header, never through port 3's connector.** The Bonnet passes every matrix pin through a 74AHCT245 level shifter, from the Pi to the panel only. A switch on port 3's R2 pin never reaches BCM26, and closing it shorts the shifter's driven output. On a Zero 2 W under a Bonnet, the header's solder joints on the Pi's underside are the place (pin 1's pad is square).
- **Port 3 of the Triple Bonnet is reserved.** With all three chains, the Bonnet uses BCM2–27, and in hzeller's `regular` mapping BCM26 drives port 3's second red (R2). So port 3 stays disconnected and marked, and a board runs at most two chains (parallel ≤ 2), which covers all three profiles. A future board that needs all three ports takes a separate input, such as a USB GPIO controller. ([Triple Bonnet pinout](https://learn.adafruit.com/adafruit-triple-led-matrix-bonnet-for-raspberry-pi-with-hub75/pinouts), [hzeller's wiring table](https://github.com/hzeller/rpi-rgb-led-matrix/blob/master/wiring.md))
- **Not with `adafruit-hat-pwm`.** That mapping, the sink's default (`tools/board_frame_sink.py --gpio-mapping`), drives GPIO26 as row address B. So the reference board gets no button.
- **Measured (2026-12-21):** with `regular` and one port, BCM26 and BCM16 stayed undriven inputs through a run of the sink (`pinctrl get 26,16`, every half second).
- **A display switch (proposed) on BCM16,** physical pin 36, port 3's second green (G2), with ground on pin 34: a maintained switch, such as a pull chain, wired like the button. Open or missing means dark; closed lets the schedule run. The pull-up makes a broken wire read as open, so it fails dark. Leave the RESET input parked until its hold logic is verified.
- **The reader** is a small libgpiod service at normal priority, off the refresh core if one is isolated. It never runs on, or blocks, hzeller's refresh thread.

## Leading choice (to confirm with a prototype)

- **The board:** a Pi Zero 2 W plus the Triple Bonnet (two ports) plus Waveshare P4 panels, with a 5 V supply sized to the panel count, and a RESET button.
- **The prototype:** one Zero 2 W and one bonnet, to bring up the app on the device (STATUS, Next 2), measure its render cost natively (its fit is projected from the 3A+ until then), and settle the panel type.
  - **Ordered 2026-11-28:** a new Zero 2 W (eBay) and two Triple Bonnets (Adafruit).
  - The bonnet plugs onto the Pi's 40-pin header. A bare Zero 2 W needs one soldered on.
  - **The button's parts:** a recessed, normally open momentary switch, a resistor of about 10 kΩ for the pull-up, an optional 1 kΩ series resistor, and hookup wire to pins 37 and 39.
