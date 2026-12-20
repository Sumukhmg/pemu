// SPDX-License-Identifier: Apache-2.0
// FPGA stand-in for the IHP 64x16 SRAM macro: synchronous read, one port. Infers block or LUT
// RAM. `make -C test SRAM_MODEL=../fpga/fpga_sram.v` runs the chip tests on it.
`default_nettype none
module RM_IHPSG13_1P_64x16_c2 (
    input  wire        A_CLK,
    input  wire        A_MEN,
    input  wire        A_WEN,
    input  wire        A_REN,
    input  wire [5:0]  A_ADDR,
    input  wire [15:0] A_DIN,
    input  wire        A_DLY,
    output reg  [15:0] A_DOUT
);
  reg [15:0] mem [0:63];
  always @(posedge A_CLK)
    if (A_MEN) begin
      if (A_WEN) mem[A_ADDR] <= A_DIN;
      if (A_REN) A_DOUT <= mem[A_ADDR];
    end
endmodule
