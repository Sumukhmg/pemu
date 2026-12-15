/*
 * Host port: SPI target, mode 0, MSB first, oversampled by clk (SCK <= clk / 8).
 * A transfer is 5 bytes: {rw, addr[6:0]} then 32 data bits. rw = 1 reads: the register
 * is sampled right after the command byte and shifted out on MISO during the data bytes.
 * CS_n may stay low across back-to-back transfers.
 * SPDX-License-Identifier: Apache-2.0
 */
`default_nettype none

module pemu_host (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        sck_in,
    input  wire        cs_n_in,
    input  wire        mosi_in,
    output wire        miso,
    output reg         wr_en,     // one-cycle strobe: write wdata to addr
    output reg         rd_en,     // one-cycle strobe: addr is being read (pops RX FIFOs)
    output reg  [6:0]  addr,
    output reg  [31:0] wdata,
    input  wire [31:0] rdata      // value of addr, sampled while rd_en
);
  // 2-flop synchronizers, plus one more SCK stage for edge detection
  reg [2:0] sck_s;
  reg [1:0] cs_s, mosi_s;
  always @(posedge clk) begin
    sck_s  <= {sck_s[1:0], sck_in};
    cs_s   <= {cs_s[0], cs_n_in};
    mosi_s <= {mosi_s[0], mosi_in};
  end
  wire rise = sck_s[1] & ~sck_s[2];
  wire fall = ~sck_s[1] & sck_s[2];
  wire cs_n = cs_s[1];

  reg [2:0]  bitn;
  reg [2:0]  byten;   // 0 = command byte, 1..4 = data bytes
  reg [7:0]  sh;
  reg [31:0] out_sh;
  reg        rw;
  wire [7:0] sh_n = {sh[6:0], mosi_s[1]};
  assign miso = out_sh[31];

  always @(posedge clk) begin
    wr_en <= 0;
    rd_en <= 0;
    if (!rst_n || cs_n) begin
      bitn <= 0; byten <= 0; out_sh <= 0; rw <= 0;
    end else begin
      if (rd_en) out_sh <= rdata;
      if (rise) begin
        sh <= sh_n;
        bitn <= bitn + 3'd1;
        if (bitn == 7) begin
          byten <= byten == 4 ? 3'd0 : byten + 3'd1;
          if (byten == 0) begin
            rw <= sh_n[7];
            addr <= sh_n[6:0];
            rd_en <= sh_n[7];
          end else begin
            wdata <= {wdata[23:0], sh_n};
            if (byten == 4 && !rw) wr_en <= 1;
          end
        end
      end
      // present the next MISO bit after each falling edge of the data phase, except the
      // one right after the command byte (bit 31 is already on MISO then)
      if (fall && byten != 0 && !(byten == 1 && bitn == 0)) out_sh <= out_sh << 1;
    end
  end
endmodule
