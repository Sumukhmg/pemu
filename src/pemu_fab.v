/*
 * pemu pin fabric: 16 cells between the state machines and the pads. Each cell is a LUT4
 * with four 32:1 input selects and a flop. Every cell is registered: there are no
 * combinational loops to configure by accident, and each level costs one clock.
 * Semantics are defined by tools/pemu.py (class Fabric); test/test_fab.py runs both in lockstep.
 * SPDX-License-Identifier: Apache-2.0
 *
 * LUT pins are interchangeable, so each pair sees only half of the sources (half the muxes):
 *   pins 0, 1:  0-14 GPIO 0-14 as written by the SMs/host   15-18 GPIO 20-23 likewise
 *               19-27 cells 0-8   28-31 strobe of SM 0-3 (one clock per `in pins` / `out pins`)
 *   pins 2, 3:  0-15 cells 0-15   16-23 uio inputs   24-28 ui inputs   29-31 GPIO 20-22 as written
 * Route of cell c: 0 none   1 value of GPIO c   2 OE of GPIO c%8   3 value of GPIO 20 + c%4
 * If several cells are routed to one target they are ORed.
 */
`default_nettype none

module pemu_fab (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        we,
    input  wire [4:0]  waddr,    // {cell, 0}: route[21:20], sel3..sel0[19:0]   {cell, 1}: LUT[15:0]
    input  wire [21:0] wdata,
    input  wire [23:0] pad_out,
    input  wire [7:0]  pad_oe,
    input  wire [12:0] pad_in,   // synchronized {ui[4:0], uio[7:0]}
    input  wire [3:0]  strobe,
    output reg  [15:0] q,
    output reg  [23:0] gpio_out, // pad_out / pad_oe after the routed cells
    output reg  [7:0]  gpio_oe
);
  reg [15:0] lut [0:15];
  reg [19:0] sel [0:15];
  reg [1:0]  route [0:15];
  wire [31:0] src_a = {strobe, q[8:0], pad_out[23:20], pad_out[14:0]};
  wire [31:0] src_b = {pad_out[22:20], pad_in, q};
  wire _unused = &{pad_out[19:15], 1'b0};  // input-only GPIOs

  reg [23:0] o_en, o_v;
  reg [7:0]  e_en, e_v;
  integer c;
  always @(*) begin
    o_en = 0; o_v = 0; e_en = 0; e_v = 0;
    for (c = 0; c < 16; c = c + 1)
      case (route[c])
        2'd1: if (c != 15) begin o_en[c] = 1; o_v[c] = o_v[c] | q[c]; end  // GPIO 15 is input only
        2'd2: begin e_en[c%8] = 1; e_v[c%8] = e_v[c%8] | q[c]; end
        2'd3: begin o_en[20+c%4] = 1; o_v[20+c%4] = o_v[20+c%4] | q[c]; end
        default: ;
      endcase
    gpio_out = pad_out & ~o_en | o_v;
    gpio_oe  = pad_oe & ~e_en | e_v;
  end

  integer i;
  always @(posedge clk)
    for (i = 0; i < 16; i = i + 1)
      if (!rst_n) begin
        q[i] <= 0; lut[i] <= 0; sel[i] <= 0; route[i] <= 0;
      end else begin
        q[i] <= lut[i][{src_b[sel[i][19:15]], src_b[sel[i][14:10]], src_a[sel[i][9:5]], src_a[sel[i][4:0]]}];
        if (we && waddr[4:1] == i) begin
          if (waddr[0]) lut[i] <= wdata[15:0];
          else {route[i], sel[i]} <= wdata;
        end
      end
endmodule
