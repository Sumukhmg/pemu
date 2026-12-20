`default_nettype none
`timescale 1ns / 1ps
// The FPGA build's host path: jtag_host (JTAG DR scans -> SPI) driving the chip RTL.
module fpga_tb (
    input wire clk, input wire rst_n,
    input wire tck, input wire tdi, output wire tdo,
    input wire cdr, input wire sdr, input wire udr
);
  wire cs_n, sck, mosi;
  wire [7:0] uo_out, uio_out, uio_oe;
  jtag_host bridge (
      .tck(tck), .tdi(tdi), .tdo(tdo), .cdr(cdr), .sdr(sdr), .udr(udr),
      .clk(clk), .rst_n(rst_n), .cs_n(cs_n), .sck(sck), .mosi(mosi), .miso(uo_out[7])
  );
  tt_um_sumukhmg_pemu chip (
      .ui_in({cs_n, sck, mosi, 5'd0}), .uo_out(uo_out), .uio_in(8'hFF), .uio_out(uio_out),
      .uio_oe(uio_oe), .ena(1'b1), .clk(clk), .rst_n(rst_n)
  );
endmodule
