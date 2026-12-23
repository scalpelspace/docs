---
title: ScalpelSpace CAN Protocol
parent: Protocols
summary: The CAN ID scheme, node ID allocation and DBC tooling used by all ScalpelSpace CAN bus products.
nav_order: 1
---

# ScalpelSpace CAN Protocol

ScalpelSpace CAN products share one bus by splitting each CAN ID into a message
type and a node ID. One device on the bus, the **allocator**, hands out node IDs
at startup, so identical boards can be connected without setting addresses by
hand.

This page covers what is needed to connect to the bus, read its traffic and
integrate a host or custom node. The
[can_driver](https://github.com/scalpelspace/can_driver) repository is the
reference implementation, and its README holds the full protocol rules and edge
cases.

## Where to start

| Goal                                    | Use                                                                                                                                 |
|-----------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------|
| Control products from an Arduino        | [ScalpelSpace Bus](https://github.com/scalpelspace/scalpelspace_bus) library. It handles allocation and message encoding.           |
| Control products from custom C firmware | `can_driver` as the allocator, plus the driver repository of each product. See [Integrating in C](#integrating-in-c).               |
| Add a custom device to the bus          | `can_driver` as an allocatee, plus a DBC for the device. See [Custom node](#custom-node-allocatee).                                 |
| Inspect or log the bus from a computer  | A CAN interface (e.g. the [SPI-CAN 40-pin Hat]({% link products/can_hat_40/index.md %})) and a [merged DBC](#decoding-a-whole-bus). |

## Bus settings

| Setting      | Value                                                |
|--------------|------------------------------------------------------|
| Frame format | Classic CAN, 11-bit standard IDs, up to 8 data bytes |
| Bitrate      | 500 kbps                                             |
| Sample point | 87.5%                                                |
| Termination  | 120 Ohm at each physical end of the bus              |

Every device must use the same bitrate. Do not send CAN FD frames on a shared
bus, classic CAN controllers flag them as errors.

## CAN ID layout

| Bits      | Field        | Range | Meaning                                         |
|-----------|--------------|-------|-------------------------------------------------|
| `10`..`5` | `message_id` | 0..63 | What the frame contains.                        |
| `4`..`0`  | `node_id`    | 0..31 | Which device the frame is from or addressed to. |

```
CAN ID = (message_id << 5) | node_id
```

Product documentation and DBC files list each message by its **base ID**, the
CAN ID at node ID 0. Add the node ID to get the ID used on the bus. For example,
`state` has base ID `0x020`, so node 3 transmits it as `0x023`.

A lower CAN ID wins arbitration. `message_id` occupies the upper bits, so
priority follows the message type first and the node ID second.

### Reserved values

| Field        | Value  | Use                                        |
|--------------|--------|--------------------------------------------|
| `node_id`    | 0      | Unassigned                                 |
| `node_id`    | 1..30  | Assignable to devices                      |
| `node_id`    | 31     | Broadcast                                  |
| `message_id` | 0      | System sync (reserved, not currently sent) |
| `message_id` | 1..55  | Product messages                           |
| `message_id` | 56..63 | Node ID allocation (60..63 for future use) |

`message_id` values 1..55 are defined **per product**. The same value can mean
different things on different products, so a frame can only be decoded once the
product behind its node ID is known.

## Message conventions

| Pattern                         | Behaviour                                                   |
|---------------------------------|-------------------------------------------------------------|
| `<name>_set`                    | Writes a setting.                                           |
| `<name>_get`, `<name>_response` | The host sends `_get`, the device replies with `_response`. |
| `command_<type>`                | Motor control: mode, enable, fault clear and one setpoint.  |
| Other names, such as `state`    | Telemetry sent by the device without a request.             |

- **Addressing uses the CAN ID.** To send a message to a device, use that
  device's node ID in the CAN ID.
- **Motor controllers check the node ID twice.** Their `command_*` messages, and
  the `_set` and `_get` messages for controls, motion, current, StallGuard and
  encoder settings, repeat the node ID in data byte 0. The frame is ignored if
  that byte does not match.
- **Motor controllers need a node ID first.** With default firmware settings,
  those same messages are ignored until a node ID is assigned.
- **Telemetry does not wait for allocation.** Unassigned devices transmit using
  node ID 0, so data at node ID 0 cannot be traced to a specific device.

Message tables, signal scaling and DBC files are kept with each product:

| Product                                               | Message definitions                                                    |
|-------------------------------------------------------|------------------------------------------------------------------------|
| [Momentum]({% link products/momentum/index.md %})     | [momentum_driver](https://github.com/scalpelspace/momentum_driver)     |
| [MC Stepper]({% link products/mc_stepper/index.md %}) | [mc_stepper_driver](https://github.com/scalpelspace/mc_stepper_driver) |
| [MC Brushed]({% link products/mc_brushed/index.md %}) | [mc_brushed_driver](https://github.com/scalpelspace/mc_brushed_driver) |
| [MC BLDC]({% link products/mc_bldc/index.md %})       | [mc_bldc_driver](https://github.com/scalpelspace/mc_bldc_driver)       |

## Node ID allocation

The allocator runs a four-step handshake. Devices are identified by a 48-bit
hash (UID) derived from their hardware, which stays the same across resets.

| Step | Message     | CAN ID          | Sent by   | Purpose                                    |
|------|-------------|-----------------|-----------|--------------------------------------------|
| 1    | `DISCOVER`  | `0x71F`         | Allocator | Asks every device to identify itself.      |
| 2    | `ADVERTISE` | `0x720`-`0x73E` | Device    | Reports the UID and current node ID.       |
| 3    | `ASSIGN`    | `0x75F`         | Allocator | Gives one UID a node ID. Sent per device.  |
| 4    | `ACK`       | `0x761`-`0x77E` | Device    | Confirms the node ID, which is now in use. |

Use exactly **one allocator per bus**, and power the devices before it starts
discovery. A device can also be configured with a fixed node ID. It still
advertises, but the allocator reserves its ID and skips steps 3 and 4 for it.

### Payloads

Multi-byte values are little-endian (least significant byte first).

| Byte | `DISCOVER`                 | `ADVERTISE`     | `ASSIGN`              | `ACK`                 |
|------|----------------------------|-----------------|-----------------------|-----------------------|
| 0..1 | `session_id` (byte 0 only) | UID bits 0..15  | UID bits 0..15        | UID bits 0..15        |
| 2..3 | -                          | UID bits 16..31 | UID bits 16..31       | UID bits 16..31       |
| 4..5 | -                          | UID bits 32..47 | UID bits 32..47       | UID bits 32..47       |
| 6    | -                          | `session_id`    | `session_id`          | `session_id`          |
| 7    | -                          | `alloc_mode`    | `node_id` (bits 0..4) | `node_id` (bits 0..4) |
| DLC  | 1                          | 8               | 8                     | 8                     |

`session_id` changes on every run, and replies carrying a different value are
discarded. `alloc_mode` is 0 for a normal device and 1 for a fixed node ID.

### Example trace

One new device, with UID segments `0x1A2B`, `0x3C4D` and `0x5E6F`, is assigned
node ID 1 in session 1:

```
can0  71F   [1]  01                        DISCOVER   session 1
can0  720   [8]  2B 1A 4D 3C 6F 5E 01 00   ADVERTISE  unassigned, reassignable
can0  75F   [8]  2B 1A 4D 3C 6F 5E 01 01   ASSIGN     this UID -> node 1
can0  761   [8]  2B 1A 4D 3C 6F 5E 01 01   ACK        node 1 confirmed
```

### Choosing an assignment strategy

| Strategy                        | Node IDs after a power cycle              | Suited to                        |
|---------------------------------|-------------------------------------------|----------------------------------|
| FIFO (default)                  | May change                                | A single device, or first tests  |
| `can_id_strategy_uid_ascending` | Same while the set of devices is the same | A fixed set of identical devices |
| `can_id_strategy_uid_table`     | Same for every UID in the table           | Motor control and mixed products |

Use the UID table whenever commands are sent to a specific physical device. With
Arduino, the library's `uid_scan` example prints the UIDs to put in the table. A
replacement board has a new UID, so update the table when swapping hardware.

## Trying it from Linux

These steps use `can-utils` with `can0` already up at 500 kbps, see
[Linux Setup]({% link products/can_hat_40/guides/linux-setup.md %}). They let
the computer act as the allocator for a **single device**, with no other
allocator on the bus.

1. Watch the allocation messages in one terminal. The filter matches
   `message_id` 56..59.
   ```shell
   candump can0,700:780
   ```
2. In a second terminal, send `DISCOVER` with session 1.
   ```shell
   cansend can0 71F#01
   ```
3. The device replies on `0x720`. Copy the first 6 data bytes (the UID) into an
   `ASSIGN`, followed by the session (`01`) and the new node ID (`01`). This
   uses
   the UID from the example trace:
   ```shell
   cansend can0 75F#2B1A4D3C6F5E0101
   ```
4. An `ACK` on `0x761` confirms the assignment.
5. Request the firmware version from node 1. Momentum, MC Stepper and MC Brushed
   use base ID `0x3C0` for `version_get`, and reply on `0x3E0` plus the node ID.
   ```shell
   candump can0,3E1:7FF &
   cansend can0 3C1#
   ```

If a device advertises but never receives its `ASSIGN`, it ignores further
`DISCOVER` messages until it is restarted. Power cycle it and start again from
step 2.

### Reading a command frame

This MC Stepper `command_stepper` frame (base ID `0x060`) tells node 3 to move
to
an absolute position of 3.14 rad:

```
063#0309440C0000
```

| Bytes         | Value                        | Meaning                                                    |
|---------------|------------------------------|------------------------------------------------------------|
| CAN ID `063`  | `0x060` + 3                  | `command_stepper` for node 3                               |
| `03`          | 3                            | Node ID, repeated                                          |
| `09`          | `control_mode` 1, `enable` 1 | Absolute position mode (bits 0..2), driver enabled (bit 3) |
| `44 0C 00 00` | 3140                         | 3.14 rad at 0.001 rad per count, signed 32-bit             |

## Decoding a whole bus

Each product's DBC file describes one device at node ID 0. To decode a bus with
several devices, `generate_merged_dbc.py` combines the DBC files and shifts each
to its node ID. The result opens in DBC-aware tools such as SavvyCAN or
`cantools`.

This only works if node IDs are stable, so use the UID table strategy or fixed
node IDs. See
[Generate Merged DBC](https://github.com/scalpelspace/can_driver#3-generate-merged-dbc-python-script)
for usage.

## Integrating in C

`can_driver` does not access hardware. The application supplies a transmit
function, passes in received frames and runs the state machine regularly.

| File                      | Allocator | Allocatee |
|---------------------------|:---------:|:---------:|
| `can_driver.c`            |     x     |     x     |
| `can_id.c`                |     x     |     x     |
| `can_id_allocation_dbc.c` |     x     |     x     |
| `can_id_allocator.c`      |     x     |           |
| `can_id_allocatee.c`      |           |     x     |

Each product driver repository already includes `can_driver` as a submodule.
Compile only one copy when using several of them.

In the examples below, `board_can_send()` and `board_uid_hash48()` stand for
functions provided by the application.

### Host (allocator)

```c
#include "can_id_allocator.h"

static bool can_tx(const can_message_t *msg, const uint8_t data[8]) {
  return board_can_send(msg->message_id, data, msg->dlc);
}

static void on_allocated(uint16_t uids_0[CAN_ID_MAX_NODES],
                         uint16_t uids_1[CAN_ID_MAX_NODES],
                         uint16_t uids_2[CAN_ID_MAX_NODES],
                         can_node_id_t node_ids[CAN_ID_MAX_NODES],
                         can_node_id_t node_count) {
  // uids_x[i] now answers at node_ids[i], for i < node_count.
}

void bus_start(void) {
  const allocator_config_t config = {
      .can_tx_func = can_tx,
      .allocator_assigned_func = on_allocated,
      .strategy = can_id_strategy_uid_ascending,
  };
  can_id_allocator_start(config);
  // Start a discovery timer here (e.g. 500 ms).
}

// When the discovery timer expires.
void bus_discovery_timeout(void) { can_id_allocator_end_discovery(); }

// For every received frame.
void bus_on_rx(const can_header_t *header, const uint8_t *data) {
  can_rx_can_id_allocator_advertise(header, data);
  can_rx_can_id_allocator_ack(header, data);
}

// Regularly, from the main loop or a scheduler.
void bus_run(void) { can_id_allocator_state_machine(); }
```

- **Queue transmissions.** All `ASSIGN` messages are sent back to back in one
  `can_id_allocator_state_machine()` call, up to 30 of them. The return value of
  the transmit function is not checked, so a frame dropped by a full hardware
  mailbox is lost and allocation stalls.
- **Add an ACK timeout.** If the callback has not run after a set time, call
  `can_id_allocator_start()` again. As a reference, the Arduino library uses a
  500 ms discovery window and a 250 ms ACK timeout.

### Sending and decoding messages

The generated DBC files provide a `can_message_t` for each message. This example
sends the stepper command from
[Reading a command frame](#reading-a-command-frame):

```c
#include "can_id.h"
#include "mc_stepper_can_dbc.h"

bool stepper_move_to(can_node_id_t node_id, double position_rad) {
  const can_message_t *msg =
      &dbc_messages[MC_STEPPER_CAN_DBC_IDX_COMMAND_STEPPER];
  const can_signal_t *s = msg->signals;
  uint8_t data[8] = {0};

  pack_signal_raw32(&s[0], data, node_id); // node_id.
  pack_signal_raw32(&s[1], data, 1);       // control_mode: absolute position.
  pack_signal_raw32(&s[2], data, 1);       // enable.
  pack_signal_raw32(&s[5], data,           // target_position_abs.
                    physical_to_raw(position_rad, &s[5]));

  // Base ID + node ID. The generated tables are const, so add it here.
  return board_can_send(msg->message_id | node_id, data, msg->dlc);
}
```

For received frames, use `can_id_unpack()` to get the message and node IDs, then
call `decode_signal()` with the matching signal to get its value in physical
units. `physical_to_raw()` limits values to the signal's range in the DBC, so an
out-of-range setpoint is clamped and not rejected.

Some signals share the same bytes, such as the setpoints for each control mode.
Check `can_signal_is_active()` before decoding or packing them generically.

### Custom node (allocatee)

```c
#include "can_id_allocatee.h"

static can_node_id_t my_node_id = CAN_ID_NODE_ID_UNASSIGNED;

static bool can_tx(const can_message_t *msg, const uint8_t data[8]) {
  return board_can_send(msg->message_id, data, msg->dlc);
}

static void on_assigned(can_node_id_t node_id) { my_node_id = node_id; }

void node_start(void) {
  const allocatee_config_t config = {
      .can_tx_func = can_tx,
      .get_uid_hash48_func = board_uid_hash48,
      .allocatee_assigned_func = on_assigned,
      .alloc_mode = CAN_ALLOC_MODE_REASSIGNABLE,
      .node_id = my_node_id,
  };
  can_id_allocatee_start(config);
}

// For every received frame.
void node_on_rx(const can_header_t *header, const uint8_t *data) {
  can_rx_can_id_allocatee_discovery(header, data);
  can_rx_can_id_allocatee_assignment(header, data);
}

// Regularly, from the main loop or a scheduler.
void node_run(void) { can_id_allocatee_state_machine(); }
```

- **Run the state machine often.** Replying to `DISCOVER` or `ASSIGN` takes two
  calls to `can_id_allocatee_state_machine()`. ScalpelSpace products call it
  every 20 ms. A slow interval can miss the discovery window.
- **Use the node ID everywhere.** Once assigned, add it to the ID of every
  message the device sends, and to the IDs it accepts.
- **Define messages in a DBC** using `message_id` 1..55 at node ID 0, then
  generate the C tables with `generate_can_defs.py`.

Read the
[implementer notes](https://github.com/scalpelspace/can_driver#22-implementer-notes)
before shipping either role. They cover timeouts, restarts, duplicate node IDs
and custom assignment strategies.

## Troubleshooting

| Symptom                                         | Check                                                                                                                          |
|-------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------|
| No frames at all, or the interface goes bus-off | Bitrate, CAN high/low wiring, common ground and termination. With power off, CAN high to CAN low should measure about 60 Ohm.  |
| No reply to `DISCOVER`                          | The device was powered and running before discovery. If it was interrupted during an earlier allocation, power cycle it.       |
| `ADVERTISE` appears but no `ASSIGN`             | The allocator's discovery window was closed with `can_id_allocator_end_discovery()`, and the session values match.             |
| Allocation never completes                      | At least one device did not `ACK`. Compare the `ASSIGN` and `ACK` frames to find its UID, and check for dropped transmissions. |
| Telemetry works but motor commands do nothing   | The device has a node ID, and data byte 0 matches it.                                                                          |
| Commands reach the wrong device                 | Node IDs changed after a power cycle. Use the UID table strategy.                                                              |
| Two devices respond on the same ID              | More than one allocator, or two devices with the same fixed node ID.                                                           |
