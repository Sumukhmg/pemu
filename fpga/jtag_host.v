// SPDX-License-Identifier: Apache-2.0
// FPGA-only host bridge: a PC drives pemu's host port over the USB-Blaster cable, through an
// Intel virtual JTAG node (pemu_de10.v connects sld_virtual_jtag to the TCK-side ports).
// Each 40-bit DR scan shifts in {rw, addr[6:0], data[31:0]} (LSB first) and returns
// {8'h0, the data read by the previous transfer}. Update-DR starts the SPI transfer.
`default_nettype none
module jtag_host (
    input  wire tck, input wire tdi, output wire tdo,
    input  wire cdr, input wire sdr, input wire udr,   // virtual_state_cdr / sdr / udr
    input  wire clk, input wire rst_n,
    output wire cs_n, output wire sck, output wire mosi, input wire miso
);
  reg [39:0] dr, cmd;
  reg        req = 1'b0;          // FPGA power-up value
  wire [31:0] resp;
  assign tdo = dr[0];
  // ponytail: resp and cmd cross clock domains unsynchronized. Safe because the PC's scans are
  // milliseconds apart and a transfer takes 11 us; a faster host would need a handshake.
  always @(posedge tck) begin
    if (cdr) dr <= {8'h0, resp};
    if (sdr) dr <= {tdi, dr[39:1]};
    if (udr) begin cmd <= dr; req <= ~req; end
  end

  reg [2:0] req_s;
  always @(posedge clk) req_s <= {req_s[1:0], req};
  spi_master spi (
      .clk(clk), .rst_n(rst_n), .go(req_s[2] ^ req_s[1]), .cmd(cmd), .resp(resp), .busy(),
      .cs_n(cs_n), .sck(sck), .mosi(mosi), .miso(miso)
  );
endmodule
