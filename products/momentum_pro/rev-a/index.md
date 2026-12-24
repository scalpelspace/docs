---
title: Momentum Pro Rev A
layout: datasheet
product: momentum_pro
revision: rev_a
nav_exclude: true
---

<!-- Text above the details marker is the short "Overview" near the top of the
     datasheet. Text below it becomes the "Detailed description" section, placed
     just before "Firmware and software". The shared product description comes
     from _data/products/momentum_pro/product.yml. -->

<!-- Board top and bottom, side by side. -->
<div class="ds-figure-row">
  <figure>
    <img src="assets/momentum_pro_rev-a-top.png" alt="Board top">
    <figcaption>Top</figcaption>
  </figure>
  <figure>
    <img src="assets/momentum_pro_rev-a-bottom.png" alt="Board bottom">
    <figcaption>Bottom</figcaption>
  </figure>
</div>

<!-- details -->

### Power supply

The board is powered from `VIN` on the `Power and CAN` connector (J3), from 6 V
to 29 V. An onboard buck converter generates 5 V, which feeds a 3.3 V LDO.

The `3V3` pins on the `SPI` (J4) and `I2C` (J5) connectors are outputs from the
onboard LDO, which also supplies the onboard sensors and MCU.

### SPI interface

Unlike Momentum, the SPI pins are not level shifted. Use a 3.3 V logic host, or
an external level shifter with a 5 V host.

### STM32L432KC flashing

The STM32L432KC can be flashed in 2 different ways:

1. SWD via the Tag-Connect TC2050 interface (J1).
2. UART bootloader via the `UART breakout` (J2).

For the UART bootloader, use [Blasher](/products/blasher/) with the flashing web
app [blasher.scalpelspace.com](https://blasher.scalpelspace.com). The
`UART breakout` connects to Blasher pin for pin. Blasher does not power the
board, so `VIN` must be supplied separately.
