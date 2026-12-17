/*
 * pemu: programmable protocol emulator. Four state machines (pemu_sm), a host SPI port
 * (pemu_host) and the pad/IRQ glue. Register map: docs/isa.md, "Host interface".
 * SPDX-License-Identifier: Apache-2.0
 *
 * GPIO index space seen by the SMs (24 pins):
 *   0-7   uio[7:0]   bidirectional (OE from the SMs)
 *   8-14  uo[6:0]    output only (OE ignored, reads back the driven value)
 *   15-19 ui[4:0]    input only
 *   20-23 internal   reads back the driven value: SM-to-SM signals, no pad
 * Host port: ui[7] CS_n, ui[6] SCK, ui[5] MOSI, uo[7] MISO.
 */
`default_nettype none

module tt_um_sumukhmg_pemu (
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
);
  localparam [31:0] ID = 32'h50454D55;  // "PEMU"

  // ------------------------------------------------------------ host port
  wire        wr_en, rd_en, miso;
  wire [6:0]  addr;
  wire [31:0] wdata;
  reg  [31:0] rdata;
  pemu_host host (
      .clk(clk), .rst_n(rst_n), .sck_in(ui_in[6]), .cs_n_in(ui_in[7]), .mosi_in(ui_in[5]),
      .miso(miso), .wr_en(wr_en), .rd_en(rd_en), .addr(addr), .wdata(wdata), .rdata(rdata)
  );

  // ------------------------------------------------------------ registers
  reg  [3:0]  sm_en, sm_restart;
  reg  [23:0] pad_out, pad_oe;
  reg  [7:0]  irq;
  reg  [31:0] cfg [0:23];  // per SM: 6 words at index sm*6 + k

  // synchronized pad inputs: uio[7:0], ui[4:0]
  reg  [12:0] in_s1, in_s2;
  always @(posedge clk) begin
    in_s1 <= {ui_in[4:0], uio_in};
    in_s2 <= in_s1;
  end

  // pin fabric: cells may replace what the SMs drive on a pad
  wire [15:0] fab;
  wire [3:0]  strobe;
  wire [23:0] gpio_out;
  wire [7:0]  gpio_oe;
  pemu_fab fabric (
      .clk(clk), .rst_n(rst_n), .we(wr_en && addr >= 7'h30 && addr < 7'h50),
      .waddr({~addr[4], addr[3:0]}), .wdata(wdata[21:0]),
      .pad_out(pad_out), .pad_oe(pad_oe[7:0]), .pad_in(in_s2), .strobe(strobe),
      .q(fab), .gpio_out(gpio_out), .gpio_oe(gpio_oe)
  );
  wire [23:0] pin_in = {gpio_out[23:20], in_s2[12:8], gpio_out[14:8], in_s2[7:0]};

  // ------------------------------------------------------------ state machines
  wire [23:0] owm [0:3], owd [0:3], ewm [0:3], ewd [0:3];
  wire [7:0]  iset [0:3], iclr [0:3];
  wire [2:0]  txl [0:3], rxl [0:3];
  wire [31:0] rxd [0:3];

  genvar i;
  generate
    for (i = 0; i < 4; i = i + 1) begin : g_sm
      wire [31:0] c0 = cfg[i*6+0], c1 = cfg[i*6+1], c2 = cfg[i*6+2];
      wire [31:0] c3 = cfg[i*6+3], c4 = cfg[i*6+4], c5 = cfg[i*6+5];
      wire        sel = addr[6:3] == 4'd2 + i;  // 0x10 + 8*i .. +7
      pemu_sm sm (
          .clk(clk), .rst_n(rst_n & ~sm_restart[i]), .en(sm_en[i]),
          .imem_we(wr_en && sel && addr[2:0] == 3'd6),
          .imem_addr(wdata[21:16]), .imem_wdata(wdata[15:0]),
          .clkdiv(c0[15:0]),
          .out_base(c1[4:0]), .out_count(c1[9:5]), .set_base(c1[14:10]), .set_count(c1[17:15]),
          .side_base(c1[22:18]), .side_set(c1[24:23]), .side_pindirs(c1[25]), .in_base(c1[30:26]),
          .jmp_pin(c2[4:0]), .wrap_bottom(c2[10:5]), .wrap_top(c2[16:11]),
          .in_shift_right(c2[17]), .out_shift_right(c2[18]), .autopush(c2[19]), .autopull(c2[20]),
          .push_thresh(c2[26:21]),
          .crc_width(c3[5:0]), .crc_reflect(c3[6]), .crc_tap(c3[8:7]), .stuff_mode(c3[10:9]),
          .stuff_n(c3[14:11]), .stuff_pad(c3[23:21]), .pull_thresh(c3[20:15]),
          .crc_poly(c4), .crc_init(c5),
          .pin_in(pin_in), .fab(fab), .strobe(strobe[i]), .out_wmask(owm[i]), .out_wdata(owd[i]), .oe_wmask(ewm[i]), .oe_wdata(ewd[i]),
          .irq_in(irq), .irq_set(iset[i]), .irq_clr(iclr[i]),
          .tx_push(wr_en && addr == 7'h08 + i), .tx_data(wdata), .tx_level(txl[i]),
          .rx_pop(rd_en && addr == 7'h0C + i), .rx_data(rxd[i]), .rx_level(rxl[i])
      );
    end
  endgenerate

  // pad writes: SM0..SM3 in order (higher wins), then host writes
  reg [23:0] o_n, e_n;
  integer k;
  always @(*) begin
    o_n = pad_out;
    e_n = pad_oe;
    for (k = 0; k < 4; k = k + 1) begin
      o_n = o_n & ~owm[k] | owd[k];
      e_n = e_n & ~ewm[k] | ewd[k];
    end
    if (wr_en && addr == 7'h03) o_n = wdata[23:0];
    if (wr_en && addr == 7'h04) e_n = wdata[23:0];
  end

  wire [7:0] irq_set = iset[0] | iset[1] | iset[2] | iset[3];
  wire [7:0] irq_clr = iclr[0] | iclr[1] | iclr[2] | iclr[3] |
                       (wr_en && addr == 7'h02 ? wdata[7:0] : 8'd0);  // host: write 1 to clear

  always @(posedge clk) begin
    if (!rst_n) begin
      sm_en <= 0; sm_restart <= 0; pad_out <= 0; pad_oe <= 0; irq <= 0;
    end else begin
      pad_out <= o_n;
      pad_oe <= e_n;
      irq <= irq & ~irq_clr | irq_set;
      sm_restart <= 0;
      if (wr_en && addr == 7'h00) begin
        sm_en <= wdata[3:0];
        sm_restart <= wdata[7:4];
      end
    end
  end

  // config registers: write-only, no reset (host writes them before enabling an SM)
  always @(posedge clk)
    if (wr_en && addr >= 7'h10 && addr < 7'h30 && addr[2:0] < 3'd6)
      cfg[(addr[6:3] - 4'd2) * 6 + addr[2:0]] <= wdata;

  always @(*) begin
    case (addr)
      7'h00: rdata = {28'd0, sm_en};
      7'h01: rdata = {8'd0, rxl[3], txl[3], rxl[2], txl[2], rxl[1], txl[1], rxl[0], txl[0]};
      7'h02: rdata = {24'd0, irq};
      7'h03: rdata = {8'd0, pad_out};
      7'h04: rdata = {8'd0, pad_oe};
      7'h05: rdata = {8'd0, pin_in};
      7'h06: rdata = {16'd0, fab};
      7'h07: rdata = ID;
      7'h0C: rdata = rxd[0];
      7'h0D: rdata = rxd[1];
      7'h0E: rdata = rxd[2];
      7'h0F: rdata = rxd[3];
      default: rdata = 0;
    endcase
  end

  assign uio_out = gpio_out[7:0];
  assign uio_oe  = gpio_oe;
  assign uo_out  = {miso, gpio_out[14:8]};

  wire _unused = &{ena, 1'b0};
endmodule
