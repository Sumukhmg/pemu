// SPDX-License-Identifier: Apache-2.0
// pemu on a Terasic DE10-Standard (Cyclone V SX 5CSXFC6D6F31C6N). The chip RTL is unchanged;
// only the SRAM macro is replaced (fpga_sram.v). Port names follow Terasic System Builder
// (CLOCK, Button x4, Switch x10, LED x10, GPIO header), which also writes the pin assignments.
//
// 40-pin GPIO header (3.3 V), pemu pin by GPIO[n]:
//   GPIO[0]  host CS_n   (ui[7])      GPIO[4..10]  uo[0..6]  (GPIO 8-14)
//   GPIO[1]  host SCK    (ui[6])      GPIO[11..15] ui[0..4]  (GPIO 15-19)
//   GPIO[2]  host MOSI   (ui[5])      GPIO[16..23] uio[0..7] (GPIO 0-7, bidirectional)
//   GPIO[3]  host MISO   (uo[7])
// KEY[0] resets. LEDR[7:0] show uo_out, LEDR[8] PLL locked, LEDR[9] running.
`default_nettype none
module pemu_de10 (
    input  wire        CLOCK_50,
    input  wire [3:0]  KEY,
    input  wire [9:0]  SW,
    output wire [9:0]  LEDR,
    inout  wire [35:0] GPIO
);
  wire clk, locked;
  altera_pll #(
      .fractional_vco_multiplier("false"),
      .reference_clock_frequency("50.0 MHz"),
      .operation_mode("direct"),
      .number_of_clocks(1),
      .output_clock_frequency0("60.000000 MHz"),
      .phase_shift0("0 ps"),
      .duty_cycle0(50),
      .pll_type("General"),
      .pll_subtype("General")
  ) pll (
      .refclk(CLOCK_50), .rst(~KEY[0]), .outclk(clk), .locked(locked),
      .fboutclk(), .fbclk(1'b0)
  );

  reg [1:0] rst_s;
  always @(posedge clk) rst_s <= {rst_s[0], locked & KEY[0]};

  wire [7:0] ui_in = {GPIO[0], GPIO[1], GPIO[2], GPIO[15:11]};
  wire [7:0] uo_out, uio_out, uio_oe;
  tt_um_sumukhmg_pemu chip (
      .ui_in(ui_in), .uo_out(uo_out),
      .uio_in(GPIO[23:16]), .uio_out(uio_out), .uio_oe(uio_oe),
      .ena(1'b1), .clk(clk), .rst_n(rst_s[1])
  );

  assign GPIO[3] = uo_out[7];
  assign GPIO[10:4] = uo_out[6:0];
  genvar i;
  generate
    for (i = 0; i < 8; i = i + 1) begin : g_uio
      assign GPIO[16 + i] = uio_oe[i] ? uio_out[i] : 1'bz;
    end
  endgenerate
  assign GPIO[35:24] = 12'bz;
  assign {GPIO[15:11], GPIO[2:0]} = 8'bz;
  assign LEDR = {rst_s[1], locked, uo_out};
endmodule
