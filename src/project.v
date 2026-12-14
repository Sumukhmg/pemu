/*
 * Copyright (c) 2026 pemu-asic contributors
 * SPDX-License-Identifier: Apache-2.0
 *
 * Week-1 flow stub: continuously transmits ui_in as 8N1 UART on uo_out[0].
 * Replaced by the programmable core once the GDS/precheck flow is proven.
 */

`default_nettype none

module tt_um_sumukhmg_pemu #(
    parameter DIV = 521  // 60 MHz / 115200 baud
) (
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
);

  reg [9:0]  baud;
  reg [3:0]  bitn;
  reg [9:0]  shreg;  // {stop, data[7:0], start}, shifted out LSB first

  always @(posedge clk) begin
    if (!rst_n) begin
      baud  <= 0;
      bitn  <= 0;
      shreg <= 10'h3ff;
    end else if (baud != DIV - 1) begin
      baud <= baud + 1;
    end else begin
      baud <= 0;
      if (bitn == 9) begin
        bitn  <= 0;
        shreg <= {1'b1, ui_in, 1'b0};
      end else begin
        bitn  <= bitn + 1;
        shreg <= {1'b1, shreg[9:1]};
      end
    end
  end

  assign uo_out  = {7'b0, shreg[0]};
  assign uio_out = 0;
  assign uio_oe  = 0;

  wire _unused = &{ena, uio_in, 1'b0};

endmodule
