// SPDX-License-Identifier: Apache-2.0
// FPGA-only host: one pemu host-port transfer (command byte + 32 data bits, mode 0, MSB first)
// per `go` pulse, SCK = clk/16. `resp` holds the 32 bits read on MISO; `busy` while running.
`default_nettype none
module spi_master (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        go,
    input  wire [39:0] cmd,     // {rw, addr[6:0], data[31:0]}
    output reg  [31:0] resp,
    output wire        busy,
    output reg         cs_n,
    output reg         sck,
    output wire        mosi,
    input  wire        miso
);
  reg [39:0] sh;
  reg [6:0]  bits;    // half periods left
  reg [2:0]  div;
  assign mosi = sh[39];
  assign busy = !cs_n;
  always @(posedge clk)
    if (!rst_n) begin
      cs_n <= 1; sck <= 0; div <= 0; bits <= 0; resp <= 0;
    end else if (cs_n) begin
      if (go) begin
        sh <= cmd; cs_n <= 0; bits <= 81; div <= 0;
      end
    end else if (&div) begin
      div <= 0;
      bits <= bits - 1;
      if (bits == 1) cs_n <= 1;               // one idle half period with SCK low, then CS_n
      else if (bits > 1) begin
        sck <= ~sck & (bits != 2);
        if (sck) begin                          // falling edge: next bit out
          sh <= {sh[38:0], 1'b0};
          resp <= {resp[30:0], miso};           // MISO sampled at the end of SCK high
        end
      end
    end else
      div <= div + 1;
endmodule
