# Development Guidelines (MicroPython + Wiring)

Purpose: keep Pico code portable, maintainable, and easy for an agent (and humans) to extend.

## Canonical references (don’t duplicate these)

- Pin map (GPIO ⇄ physical header pins ⇄ special functions): `machine_context/pico_2_w-pins.yaml`
- Hardware inventory + safety rules: `machine_context/inventory.yaml`
- 37-in-1 kit sensor/module index: `machine_context/37-in-1_Sensors_and_Actuators.yaml`
  - Raw tutorial reference (labels like `S/+/-`, `VCC-5V`, `AO/DO`): `machine_context/37-in-1_Sensors&Actuators.txt`

When writing new code/docs, always reference these paths rather than re-stating tables.

## Repo code structure rules

- Everything intended to be deployed to the Pico lives under `pico/`.
- `pico/main.py` is the boot entrypoint; keep it tiny.
- Put reusable code in `pico/app/`.
- Third-party libs you copy to device go in `pico/lib/`.

## Rules for new app modules (files in `pico/app/`)

All modules that will be imported from `pico/main.py` or `pico/app/main.py` must be **import-safe**:

- No infinite loops at module top-level.
- No hardware side effects at import time (don’t turn pins on/off at import).
- Only define constants, classes, and functions at top-level.
- Provide a clear callable API, usually one of:
  - `run_forever(...)` function for demos
  - a class with `update()` and/or `run_forever()`
  - a driver-style class with `read()` / `write()` methods

Recommended naming:

- `hw_<thing>.py` for hardware drivers (LEDs, ADCs, buttons, buzzers)
- `svc_<thing>.py` for services (Wi-Fi, MQTT, logging)
- `demo_<thing>.py` or `hardware_example_<thing>.py` for runnable demos

## Function/module documentation requirements

Every new hardware-facing module should include a docstring with:

- `REFS:` with canonical context file paths
- `WIRING:` one or more WIRING1 lines (defined below)
- `PINS:` listing the default GPIO numbers used in code
- `SAFETY:` any power/rail warnings (especially VBUS)

Docstring template (copy/paste):

REFS:
- machine_context/pico_2_w-pins.yaml
- machine_context/inventory.yaml
- machine_context/37-in-1_Sensors_and_Actuators.yaml

PINS:
- BUTTON=GP14
- BUZZER=GP15

WIRING:
- (WIRING1 lines here)

SAFETY:
- never_connect_vbus_to_gpio
- common_ground_required

## Pin naming rules

- In code, use GPIO numbers (`Pin(14)` means `GP14`).
- In docs, always prefer `GP<n>`.
- For wiring docs, include physical header pins from the pin map when possible.
  - Allowed: GPIO-only (`PICO:GP15`) for quick notes.
  - Preferred: include header pin (`PICO:GP15@H20`) for unambiguous wiring.

Rails must match the pin map naming:

- `3V3_OUT`, `VBUS`, `VSYS`, `GND`, `AGND`, `ADC_VREF`, `RUN`

Safety baseline:

- Never connect `VBUS` (USB 5V) to any `GP<n>`.
- You may power *some* modules from `VBUS` if they’re rated for 5V, but their signal pins must still be 3.3V-safe and grounds must be common.

## Module pin label rules (kit-friendly)

- Preserve silkscreen labels verbatim: `S`, `+`, `-`, `VCC`, `GND`, `AO`, `DO`, `SDA`, `SCL`, etc.
- Treat `S` as signal, `+`/`VCC` as supply, `-`/`GND` as ground.

## WIRING1 shorthand (unambiguous wiring diagrams)

Goal: a compact, grep-friendly wiring diagram format that is unambiguous.

### Line format

`WIRING1 NET <net_name>: <endpoint> <link> <endpoint> [; <attr>=<value> ...]`

- `<link>`:
  - `->` directed (source to sink)
  - `<->` shared/bidirectional (e.g., I2C)
  - `--` insert inline components (series)

### Endpoints

- Pico GPIO: `PICO:GP<n>` or `PICO:GP<n>@H<m>` (preferred)
- Pico rails: `PICO:<RAIL>` or `PICO:<RAIL>@H<m>`
- Module pin: `MOD:<name>.<pin>` (pin is silkscreen label)
- Discrete part pin: `PART:<ref>.<pin>` (e.g., `PART:LED1.A`, `PART:Q1.C`)

### Inline components

Use `--` chains:

- `R1(330ohm)` / `R2(4.7kohm)` / `R3(1Mohm)`
- `Q1(2N2222)`
- `D1(1N4148)`

### Common attributes

- `DIR=IN|OUT|BIDIR`
- `MODE=GPIO|PWM|ADC|I2C|SPI|UART`
- `PULL=UP_INT|DOWN_INT|NONE|UP(<value>)-><endpoint>|DOWN(<value>)-><endpoint>`
- `ACTIVE=HIGH|LOW`
- `ADDR=0x..` (I2C)
- `NOTE=<underscored_text>`

Defaults / conventions:

- For I2C, default pull-ups are assumed needed unless a module explicitly includes them:
  - Use `PULL=UP(4.7kohm)->PICO:3V3_OUT@H36` on SDA and SCL.

## Examples (using current demo pins)

### 1) LED + series resistor (GPIO output)

- WIRING1 NET LED_A: PICO:GP15@H20 -- R1(330ohm) -- PART:LED1.A ; DIR=OUT ; MODE=GPIO
- WIRING1 NET GND: PART:LED1.K -> PICO:GND@H18

### 2) Button module (S/+/-), active-low using internal pull-up

- WIRING1 NET BTN_S: PICO:GP14@H19 <-> MOD:Button.S ; DIR=IN ; MODE=GPIO ; PULL=UP_INT ; ACTIVE=LOW
- WIRING1 NET 3V3: MOD:Button.+ -> PICO:3V3_OUT@H36
- WIRING1 NET GND: MOD:Button.- -> PICO:GND@H18

### 3) Buzzer module (S/+/-) driven by PWM on GP15

- WIRING1 NET BUZ_S: PICO:GP15@H20 <-> MOD:Buzzer.S ; DIR=OUT ; MODE=PWM
- WIRING1 NET 3V3: MOD:Buzzer.+ -> PICO:3V3_OUT@H36
- WIRING1 NET GND: MOD:Buzzer.- -> PICO:GND@H18

### 4) Two alternating LEDs while button is pressed (GP12/GP13)

- WIRING1 NET LED12: PICO:GP12@H16 -- R2(330ohm) -- PART:LED2.A ; DIR=OUT ; MODE=PWM
- WIRING1 NET LED13: PICO:GP13@H17 -- R3(330ohm) -- PART:LED3.A ; DIR=OUT ; MODE=PWM
- WIRING1 NET GND: PART:LED2.K -> PICO:GND@H18
- WIRING1 NET GND: PART:LED3.K -> PICO:GND@H18

### 5) 2-pin buzzer via NPN transistor (when direct drive is uncertain)

- WIRING1 NET BUZ_CTL: PICO:GP15@H20 -- RB1(1kohm) -- PART:Q1.B ; DIR=OUT ; MODE=PWM
- WIRING1 NET GND: PART:Q1.E -> PICO:GND@H18
- WIRING1 NET BUZ_LOW: PART:Q1.C -> PART:BZ1.-
- WIRING1 NET BUZ_HIGH: PART:BZ1.+ -> PICO:3V3_OUT@H36

### 6) ADS1115 (I2C) example (use I2C0 pins per pin map)

- WIRING1 NET I2C0_SDA: PICO:GP0@H1 <-> MOD:ADS1115.SDA ; DIR=BIDIR ; MODE=I2C ; PULL=UP(4.7kohm)->PICO:3V3_OUT@H36 ; ADDR=0x48
- WIRING1 NET I2C0_SCL: PICO:GP1@H2 <-> MOD:ADS1115.SCL ; DIR=BIDIR ; MODE=I2C ; PULL=UP(4.7kohm)->PICO:3V3_OUT@H36
- WIRING1 NET 3V3: MOD:ADS1115.VDD -> PICO:3V3_OUT@H36
- WIRING1 NET GND: MOD:ADS1115.GND -> PICO:GND@H18
