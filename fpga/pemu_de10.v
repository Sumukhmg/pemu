// SPDX-License-Identifier: Apache-2.0
// pemu on a Terasic DE10-Standard (Cyclone V SX 5CSXFC6D6F31C6N). The chip RTL is unchanged;
// only the SRAM macro is replaced (fpga_sram.v). Port names follow Terasic System Builder
// (CLOCK, Button x4, Switch x10, LED x10, GPIO header), which also writes the pin assignments.
//
// Host: the PC, over the USB-Blaster cable (virtual JTAG -> jtag_host.v -> the SPI host port).
// 40-pin GPIO header (3.3 V), pemu pin by GPIO[n]:
//   GPIO[4..10]  uo[0..6]  (GPIO 8-14)     GPIO[16..23] uio[0..7] (GPIO 0-7, bidirectional)
//   GPIO[11..15] ui[0..4]  (GPIO 15-19)    GPIO[3] mirrors MISO (uo[7]) for a logic analyser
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

  wire tck, tdi, tdo, cdr, sdr, udr, cs_n, sck, mosi;
  sld_virtual_jtag #(
      .sld_auto_instance_index("YES"), .sld_instance_index(0), .sld_ir_width(1)
  ) vjtag (
      .tck(tck), .tdi(tdi), .tdo(tdo), .ir_in(), .ir_out(1'b0),
      .virtual_state_cdr(cdr), .virtual_state_sdr(sdr), .virtual_state_udr(udr)
  );
  wire [7:0] uo_out, uio_out, uio_oe;
  jtag_host host (
      .tck(tck), .tdi(tdi), .tdo(tdo), .cdr(cdr), .sdr(sdr), .udr(udr),
      .clk(clk), .rst_n(rst_s[1]), .cs_n(cs_n), .sck(sck), .mosi(mosi), .miso(uo_out[7])
  );

  wire [7:0] ui_in = {cs_n, sck, mosi, GPIO[15:11]};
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
  assign {GPIO[15:11], GPIO[2:0]} = 8'bz;  // inputs; GPIO[2:0] unused
  assign LEDR = {rst_s[1], locked, uo_out};
endmodule
